import asyncio
import json
import time
import uuid
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.dispatch_logger import emit_dispatch_log
from app.api.deps import CurrentActor, get_current_actor, write_audit_log
from app.core.database import get_admin_db
from app.core.langfuse_tracing import emit_child_observation, langfuse_trace_context, make_langfuse_trace_id
from app.core.llm_gateway import stream_with_failover
from app.core.runtime_config import get_runtime_settings
from app.models.agent import KnowledgeDocument
from app.rag.es_service import es_service
from app.rag.milvus_service import chunk_text, milvus_rag

router = APIRouter(prefix="/knowledge", tags=["知识库与混合 RAG 中心"])


class ChunkPreviewRequest(BaseModel):
    content: str
    chunk_size: int = 420
    chunk_overlap: int = 70


class KnowledgeDocPayload(BaseModel):
    title: str
    category: str
    visibility: str = "internal"  # public | internal
    source_type: str = "manual"  # seed | manual | upload
    chunk_size: int = 420
    chunk_overlap: int = 70
    content: str


class RetrieveRequest(BaseModel):
    query: str
    mode: str = "hybrid_rerank"  # hybrid_rerank | hybrid_rrf | dense_only | bm25_only | es_bm25 | es_milvus_hybrid_rerank
    top_k: int = 5
    category: str | None = None


class CompareRequest(BaseModel):
    query: str
    top_k: int = 3
    category: str | None = None


def _clamp_chunk_params(chunk_size: int, chunk_overlap: int) -> tuple[int, int]:
    size = max(150, min(2000, int(chunk_size or 420)))
    overlap = max(0, min(size // 2, int(chunk_overlap or 0)))
    return size, overlap


def _preset_queries(is_internal: bool) -> list[dict[str, str]]:
    public_presets = [
        {
            "label": "小程序支付回传与空耗排查",
            "tag": "技术参数检索",
            "query": "微信小程序短剧 CPS 支付回传 HMAC 签名怎么算？高点击 0 转化怎么排查？",
        },
        {
            "label": "S2S Postback 幂等防重规范",
            "tag": "API 规范",
            "query": "S2S Postback 回调需要带哪些宏参数，如何防止重复回传导致账目偏差？",
        },
        {
            "label": "高次留手游渠道选型建议",
            "tag": "渠道匹配",
            "query": "仙侠手游安卓端要求次留 30% 以上，四大流量矩阵优先推荐哪几个？",
        },
    ]
    if not is_internal:
        return public_presets

    return [
        {
            "label": "CTIT 作弊拦截与 72h 仲裁",
            "tag": "精确词+语义混合",
            "query": "CTIT 小于 3 秒怎么拦截？核减率超 15% 的 72 小时仲裁流程是什么？",
        },
        {
            "label": "季度阶梯返点与保底 ROI 上限",
            "tag": "跨段规则推理",
            "query": "季度净消耗 180 万给多少返点？S级客户申请保底 ROI 赔付上限是多少？",
        },
        {
            "label": "短剧 CPS 超 70% 分佣特批",
            "tag": "HITL 审批红线",
            "query": "短剧 CPS 分佣突破 70% 怎么审批？甲方核减申诉期有几天？",
        },
        *public_presets[:2],
    ]


@router.get("/overview")
async def get_knowledge_overview(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    cfg = await get_runtime_settings(db)
    stmt = select(KnowledgeDocument).order_by(desc(KnowledgeDocument.created_at))
    if not actor.is_internal:
        stmt = stmt.where(KnowledgeDocument.visibility == "public")
    docs = (await db.execute(stmt)).scalars().all()

    milvus_info = milvus_rag.get_collection_overview()
    es_info = await es_service.get_overview()
    categories = sorted({d.category for d in docs if d.category})
    total_chunks = sum(d.chunk_count for d in docs)

    return {
        "is_internal": actor.is_internal,
        "actor_role": actor.role,
        "pipeline_info": {
            **milvus_info,
            "es_online": es_info["online"],
            "es_cluster_status": es_info["cluster_status"],
            "es_version": es_info["version"],
            "es_index_name": es_info["knowledge_index"],
            "es_doc_count": es_info["knowledge_doc_count"],
            "embedding_model": cfg.get("embedding_model", "BAAI/bge-m3"),
            "rerank_model": cfg.get("rerank_model", "BAAI/bge-reranker-v2-m3"),
            "llm_primary_model": cfg.get("llm_primary_model", "deepseek-chat"),
            "siliconflow_configured": bool((cfg.get("siliconflow_api_key") or "").strip()),
            "llm_configured": bool(
                (cfg.get("llm_primary_api_key") or "").strip()
                or (cfg.get("llm_fallback_api_key") or "").strip()
            ),
            "total_docs": len(docs),
            "total_chunks": total_chunks,
        },
        "categories": categories,
        "documents": [
            {
                "id": str(d.id),
                "title": d.title,
                "category": d.category,
                "visibility": d.visibility,
                "source_type": d.source_type,
                "chunk_size": d.chunk_size,
                "chunk_overlap": d.chunk_overlap,
                "chunk_count": d.chunk_count,
                "char_count": len(d.content or ""),
                "milvus_synced": d.milvus_synced,
                "content": d.content,
                "created_at": d.created_at.isoformat(),
                "updated_at": d.updated_at.isoformat(),
            }
            for d in docs
        ],
        "preset_queries": _preset_queries(actor.is_internal),
    }


@router.get("/documents/{doc_id}/chunks")
async def get_document_chunks(
    doc_id: uuid.UUID,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    doc = (await db.execute(select(KnowledgeDocument).where(KnowledgeDocument.id == doc_id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="知识文档不存在")
    if not actor.is_internal and doc.visibility != "public":
        raise HTTPException(status_code=403, detail="当前甲方视角无权查看内部机密文档切片")

    chunks = milvus_rag.list_document_chunks(str(doc.id))
    synced_in_milvus = len(chunks) > 0
    if not chunks:
        raw_parts = chunk_text(doc.content, max_chars=doc.chunk_size, overlap=doc.chunk_overlap)
        chunks = [
            {
                "milvus_id": f"preview-{idx}",
                "chunk_index": idx,
                "char_count": len(part),
                "content": part,
                "visibility": doc.visibility,
            }
            for idx, part in enumerate(raw_parts)
        ]

    return {
        "document": {
            "id": str(doc.id),
            "title": doc.title,
            "category": doc.category,
            "visibility": doc.visibility,
            "chunk_size": doc.chunk_size,
            "chunk_overlap": doc.chunk_overlap,
            "chunk_count": doc.chunk_count,
            "milvus_synced": doc.milvus_synced,
            "synced_in_milvus": synced_in_milvus,
        },
        "chunks": chunks,
    }


@router.post("/chunk-preview")
async def preview_chunks(
    payload: ChunkPreviewRequest,
    actor: CurrentActor = Depends(get_current_actor),
):
    size, overlap = _clamp_chunk_params(payload.chunk_size, payload.chunk_overlap)
    parts = chunk_text(payload.content, max_chars=size, overlap=overlap)
    total_chars = len((payload.content or "").strip())
    avg_chars = round(sum(len(p) for p in parts) / len(parts)) if parts else 0
    return {
        "chunk_size": size,
        "chunk_overlap": overlap,
        "chunk_count": len(parts),
        "total_chars": total_chars,
        "avg_chunk_chars": avg_chars,
        "chunks": [
            {
                "chunk_index": idx,
                "char_count": len(p),
                "content": p,
            }
            for idx, p in enumerate(parts)
        ],
    }


@router.post("/documents")
async def create_knowledge_document(
    payload: KnowledgeDocPayload,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部运营/商务团队可新增知识文档")

    visibility = payload.visibility if payload.visibility in ("public", "internal") else "internal"
    source_type = payload.source_type if payload.source_type in ("seed", "manual", "upload") else "manual"
    size, overlap = _clamp_chunk_params(payload.chunk_size, payload.chunk_overlap)

    cfg = await get_runtime_settings(db)
    doc = KnowledgeDocument(
        title=payload.title.strip(),
        category=payload.category.strip() or "业务政策",
        visibility=visibility,
        source_type=source_type,
        chunk_size=size,
        chunk_overlap=overlap,
        content=payload.content.strip(),
    )
    db.add(doc)
    await db.flush()

    chunks, embed_source = await milvus_rag.upsert_document(
        doc_id=str(doc.id),
        title=doc.title,
        category=doc.category,
        content=doc.content,
        runtime_cfg=cfg,
        visibility=doc.visibility,
        chunk_size=doc.chunk_size,
        chunk_overlap=doc.chunk_overlap,
        flush=True,
    )
    doc.chunk_count = chunks
    doc.milvus_synced = True
    es_synced = 0
    try:
        es_synced = await es_service.upsert_knowledge_document(
            doc_id=str(doc.id),
            title=doc.title,
            category=doc.category,
            content=doc.content,
            visibility=doc.visibility,
            chunk_size=doc.chunk_size,
            chunk_overlap=doc.chunk_overlap,
        )
    except Exception:
        pass
    await write_audit_log(
        db,
        actor,
        "ADD_KNOWLEDGE_DOC",
        "knowledge_document",
        str(doc.id),
        {"title": doc.title, "visibility": visibility, "chunks": chunks, "es_synced": es_synced},
    )
    await db.commit()
    return {
        "id": str(doc.id),
        "chunk_count": chunks,
        "embed_source": embed_source,
        "visibility": doc.visibility,
        "es_synced": es_synced > 0,
    }


@router.put("/documents/{doc_id}")
async def update_knowledge_document(
    doc_id: uuid.UUID,
    payload: KnowledgeDocPayload,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部运营/商务团队可编辑知识文档")

    doc = (await db.execute(select(KnowledgeDocument).where(KnowledgeDocument.id == doc_id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="知识文档不存在")

    size, overlap = _clamp_chunk_params(payload.chunk_size, payload.chunk_overlap)
    doc.title = payload.title.strip()
    doc.category = payload.category.strip() or doc.category
    doc.visibility = payload.visibility if payload.visibility in ("public", "internal") else doc.visibility
    doc.chunk_size = size
    doc.chunk_overlap = overlap
    doc.content = payload.content.strip()

    cfg = await get_runtime_settings(db)
    chunks, embed_source = await milvus_rag.upsert_document(
        doc_id=str(doc.id),
        title=doc.title,
        category=doc.category,
        content=doc.content,
        runtime_cfg=cfg,
        visibility=doc.visibility,
        chunk_size=doc.chunk_size,
        chunk_overlap=doc.chunk_overlap,
        flush=True,
    )
    doc.chunk_count = chunks
    doc.milvus_synced = True
    es_synced = 0
    try:
        es_synced = await es_service.upsert_knowledge_document(
            doc_id=str(doc.id),
            title=doc.title,
            category=doc.category,
            content=doc.content,
            visibility=doc.visibility,
            chunk_size=doc.chunk_size,
            chunk_overlap=doc.chunk_overlap,
        )
    except Exception:
        pass
    await write_audit_log(
        db,
        actor,
        "UPDATE_KNOWLEDGE_DOC",
        "knowledge_document",
        str(doc.id),
        {"title": doc.title, "visibility": doc.visibility, "chunks": chunks, "es_synced": es_synced},
    )
    await db.commit()
    return {"id": str(doc.id), "chunk_count": chunks, "embed_source": embed_source, "es_synced": es_synced > 0}


@router.delete("/documents/{doc_id}")
async def delete_knowledge_document(
    doc_id: uuid.UUID,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部运营/商务团队可删除知识文档")

    doc = (await db.execute(select(KnowledgeDocument).where(KnowledgeDocument.id == doc_id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="知识文档不存在")

    title = doc.title
    milvus_rag.delete_document(str(doc.id))
    es_deleted = False
    try:
        es_deleted = await es_service.delete_knowledge_document(str(doc.id))
    except Exception:
        pass
    await db.delete(doc)
    await write_audit_log(db, actor, "DELETE_KNOWLEDGE_DOC", "knowledge_document", str(doc_id), {"title": title})
    await db.commit()
    return {"deleted": True, "id": str(doc_id), "es_deleted": es_deleted}


@router.post("/documents/{doc_id}/resync")
async def resync_knowledge_document(
    doc_id: uuid.UUID,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部运营/商务团队可重建文档切片")

    doc = (await db.execute(select(KnowledgeDocument).where(KnowledgeDocument.id == doc_id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="知识文档不存在")

    cfg = await get_runtime_settings(db)
    chunks, embed_source = await milvus_rag.upsert_document(
        doc_id=str(doc.id),
        title=doc.title,
        category=doc.category,
        content=doc.content,
        runtime_cfg=cfg,
        visibility=doc.visibility,
        chunk_size=doc.chunk_size,
        chunk_overlap=doc.chunk_overlap,
        flush=True,
    )
    doc.chunk_count = chunks
    doc.milvus_synced = True
    es_synced = 0
    try:
        es_synced = await es_service.upsert_knowledge_document(
            doc_id=str(doc.id),
            title=doc.title,
            category=doc.category,
            content=doc.content,
            visibility=doc.visibility,
            chunk_size=doc.chunk_size,
            chunk_overlap=doc.chunk_overlap,
        )
    except Exception:
        pass
    await write_audit_log(
        db,
        actor,
        "RESYNC_KNOWLEDGE_DOC",
        "knowledge_document",
        str(doc.id),
        {"title": doc.title, "chunks": chunks, "embed_source": embed_source, "es_synced": es_synced},
    )
    await db.commit()
    return {"id": str(doc.id), "chunk_count": chunks, "embed_source": embed_source, "es_synced": es_synced > 0}


@router.post("/rebuild-index")
async def rebuild_knowledge_index(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="无权重建全库向量索引")

    cfg = await get_runtime_settings(db)
    milvus_rag.reset_collection()
    try:
        await es_service.reset_knowledge_index()
    except Exception:
        pass
    docs = (await db.execute(select(KnowledgeDocument))).scalars().all()
    embed_source = "none"
    total_chunks = 0
    es_total_chunks = 0
    for d in docs:
        cnt, embed_source = await milvus_rag.upsert_document(
            doc_id=str(d.id),
            title=d.title,
            category=d.category,
            content=d.content,
            runtime_cfg=cfg,
            visibility=d.visibility,
            chunk_size=d.chunk_size,
            chunk_overlap=d.chunk_overlap,
            flush=False,
        )
        d.chunk_count = cnt
        d.milvus_synced = True
        total_chunks += cnt
        try:
            es_total_chunks += await es_service.upsert_knowledge_document(
                doc_id=str(d.id),
                title=d.title,
                category=d.category,
                content=d.content,
                visibility=d.visibility,
                chunk_size=d.chunk_size,
                chunk_overlap=d.chunk_overlap,
                refresh=True,
            )
        except Exception:
            pass
    if docs:
        milvus_rag.flush_collection()

    await write_audit_log(
        db,
        actor,
        "REBUILD_MILVUS_INDEX",
        "knowledge",
        "all",
        {
            "rebuilt_docs": len(docs),
            "total_chunks": total_chunks,
            "es_total_chunks": es_total_chunks,
            "embed_source": embed_source,
        },
    )
    await db.commit()
    return {
        "rebuilt_docs": len(docs),
        "total_chunks": total_chunks,
        "es_total_chunks": es_total_chunks,
        "embed_source": embed_source,
    }


@router.post("/retrieve")
async def retrieve_knowledge(
    payload: RetrieveRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    cfg = await get_runtime_settings(db)
    visibility_filter = None if actor.is_internal else "public"
    top_k = max(1, min(10, int(payload.top_k or 5)))

    lf_trace_id = make_langfuse_trace_id()
    res = await milvus_rag.diagnostic_retrieve(
        query=payload.query,
        runtime_cfg=cfg,
        mode=payload.mode,
        top_k=top_k,
        visibility_filter=visibility_filter,
        category_filter=payload.category,
    )
    emit_child_observation(
        name="MilvusHybridRAGRetrieve",
        as_type="retriever",
        trace_id=lf_trace_id,
        input_data={"query": payload.query, "mode": payload.mode, "top_k": top_k},
        output_data={
            "recall_count": res["recall_count"],
            "rerank_used": res["rerank_used"],
            "timings": res["timings"],
            "hit_titles": [h.get("doc_title") for h in res.get("hits", [])],
        },
    )
    await emit_dispatch_log(
        trace_id=f"tr_rag_{lf_trace_id[:10]}",
        tenant_id=actor.tenant_id,
        source_agent="知识库RAG中心",
        target_agent="Milvus混合检索引擎",
        event_type="HybridRAGDiagnosticSearch",
        span_type="rag",
        step_name=f"Milvus 混合检索 ({res['mode']})",
        status="success",
        model_used=res["embed_source"],
        latency_ms=int(res["timings"]["total_ms"]),
        langfuse_trace_id=lf_trace_id,
        payload={
            "mode": res["mode"],
            "rerank_used": res["rerank_used"],
            "recall_count": res["recall_count"],
            "hit_count": len(res["hits"]),
        },
        input_payload={"query": payload.query, "mode": payload.mode, "top_k": top_k, "category": payload.category},
        output_payload={
            "timings": res["timings"],
            "recall_count": res["recall_count"],
            "hits": [{"doc_title": h.get("doc_title"), "chunk_index": h.get("chunk_index"), "rerank_score": h.get("rerank_score")} for h in res.get("hits", [])],
        },
    )
    return res


@router.post("/compare")
async def compare_knowledge_strategies(
    payload: CompareRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    cfg = await get_runtime_settings(db)
    visibility_filter = None if actor.is_internal else "public"
    top_k = max(1, min(5, int(payload.top_k or 3)))
    return await milvus_rag.compare_strategies(
        query=payload.query,
        runtime_cfg=cfg,
        top_k=top_k,
        visibility_filter=visibility_filter,
        category_filter=payload.category,
    )


@router.post("/qa/stream")
async def stream_knowledge_qa(
    payload: RetrieveRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    """两阶段检索 + SSE 流式防幻觉溯源问答（回答内嵌 [1] [2] 切片引用角标）."""
    cfg = await get_runtime_settings(db)
    visibility_filter = None if actor.is_internal else "public"
    top_k = max(1, min(8, int(payload.top_k or 4)))

    async def event_stream() -> AsyncGenerator[str, None]:
        t_start = time.perf_counter()
        lf_trace_id = make_langfuse_trace_id()
        trace_id = f"tr_ragqa_{lf_trace_id[:10]}"
        try:
            async with langfuse_trace_context(
                name="knowledge_rag_qa_stream",
                trace_id=lf_trace_id,
                as_type="chain",
                user_id=str(actor.tenant_id),
                tags=["rag_qa", payload.mode],
                input_data={"query": payload.query, "mode": payload.mode, "top_k": top_k},
            ) as lf_ctx:
                retrieval_res = await milvus_rag.diagnostic_retrieve(
                    query=payload.query,
                    runtime_cfg=cfg,
                    mode=payload.mode,
                    top_k=top_k,
                    visibility_filter=visibility_filter,
                    category_filter=payload.category,
                )
                emit_child_observation(
                    name="MilvusHybridRAGRetrieve",
                    as_type="retriever",
                    trace_id=lf_trace_id,
                    input_data={"query": payload.query, "mode": payload.mode, "top_k": top_k},
                    output_data={
                        "recall_count": retrieval_res["recall_count"],
                        "rerank_used": retrieval_res["rerank_used"],
                        "timings": retrieval_res["timings"],
                        "hits": [h.get("doc_title") for h in retrieval_res.get("hits", [])],
                    },
                )
                await emit_dispatch_log(
                    trace_id=trace_id,
                    tenant_id=actor.tenant_id,
                    source_agent="知识库RAG中心",
                    target_agent="Milvus混合检索引擎",
                    event_type="HybridRAGRetrieveSpan",
                    span_type="rag",
                    step_name=f"Milvus 混合检索 ({retrieval_res['mode']})",
                    status="success",
                    model_used=retrieval_res["embed_source"],
                    latency_ms=int(retrieval_res["timings"]["total_ms"]),
                    langfuse_trace_id=lf_trace_id,
                    input_payload={"query": payload.query, "mode": payload.mode, "top_k": top_k},
                    output_payload={
                        "recall_count": retrieval_res["recall_count"],
                        "timings": retrieval_res["timings"],
                        "hits": [{"doc_title": h.get("doc_title"), "rerank_score": h.get("rerank_score")} for h in retrieval_res.get("hits", [])],
                    },
                )
                yield f"data: {json.dumps({'type': 'retrieval', 'data': retrieval_res}, ensure_ascii=False, default=str)}\n\n"

                hits = retrieval_res.get("hits") or []
                if not hits:
                    fallback_msg = (
                        "当前权限可见的知识库范围内未检索到与该问题直接匹配的制度或规范切片。"
                        if actor.is_internal
                        else "当前甲方公开自助知识库中未检索到直接匹配的公开对接说明（内部底价/风控策略不对外部甲方开放），建议联系专属商务确认。"
                    )
                    yield f"data: {json.dumps({'type': 'token', 'delta': fallback_msg}, ensure_ascii=False)}\n\n"
                    yield f"data: {json.dumps({'type': 'done', 'model_used': 'no-hit-guard', 'generation_ms': 0, 'total_ms': int((time.perf_counter() - t_start) * 1000)}, ensure_ascii=False)}\n\n"
                    return

                context_blocks = []
                for idx, h in enumerate(hits, start=1):
                    context_blocks.append(
                        f"[{idx}] 文档《{h['doc_title']}》（分类：{h['category']}，Chunk #{int(h.get('chunk_index', 0)) + 1}）\n{h['content']}"
                    )
                context_text = "\n\n---\n\n".join(context_blocks)

                sys_prompt = (
                    "你是 AdNexus 广告联盟的知识库 RAG 专家助手。请严格基于以下检索到的知识库切片回答用户问题：\n"
                    "1. 必须仅使用切片中明确存在的数字、比例、时限、接口字段与规则，禁止臆测或编造切片之外的数据。\n"
                    "2. 每个关键结论或数值后必须标注对应的切片引用角标，格式为 [1]、[2]（仅使用阿拉伯数字方括号）。\n"
                    "3. 使用简洁清晰的中文分点或小标题作答，如切片中未覆盖问题某部分请明确说明『当前检索切片未提及』。\n\n"
                    f"检索参考切片：\n{context_text}"
                )
                messages = [SystemMessage(content=sys_prompt), HumanMessage(content=payload.query)]

                queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
                t_gen_start = time.perf_counter()

                def _on_token(delta: str) -> None:
                    queue.put_nowait({"type": "token", "delta": delta})

                def _on_reset() -> None:
                    queue.put_nowait({"type": "reset"})

                cbs = [lf_ctx.callback_handler] if lf_ctx.callback_handler is not None else None

                async def _run_llm():
                    return await stream_with_failover(
                        cfg,
                        messages,
                        tools=None,
                        on_token=_on_token,
                        on_reset=_on_reset,
                        callbacks=cbs,
                        metadata={"langfuse_user_id": str(actor.tenant_id), "langfuse_tags": ["rag_qa"]},
                    )

                llm_task = asyncio.create_task(_run_llm())
                while not llm_task.done() or not queue.empty():
                    if queue.empty():
                        await asyncio.sleep(0.02)
                        continue
                    ev = queue.get_nowait()
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

                res_msg, meta = await llm_task
                if not meta.live_llm or res_msg is None:
                    # 确定性兜底总结（同样带精准 [1]..[K] 溯源角标）
                    summary_lines = ["基于知识库检索命中结果整理如下（当前为确定性引用汇总）：\n"]
                    for idx, h in enumerate(hits[:3], start=1):
                        snippet = h["content"].replace("\n", " ")[:180]
                        summary_lines.append(f"- **《{h['doc_title']}》**：{snippet}... [{idx}]")
                    fallback_text = "\n".join(summary_lines)
                    yield f"data: {json.dumps({'type': 'reset'}, ensure_ascii=False)}\n\n"
                    yield f"data: {json.dumps({'type': 'token', 'delta': fallback_text}, ensure_ascii=False)}\n\n"

                gen_ms = int((time.perf_counter() - t_gen_start) * 1000)
                total_ms = int((time.perf_counter() - t_start) * 1000)
                answer_preview = str(getattr(res_msg, "content", "") or "")[:600]
                lf_ctx.update(output={"answer_preview": answer_preview, "model_used": meta.model_used})

                await emit_dispatch_log(
                    trace_id=trace_id,
                    tenant_id=actor.tenant_id,
                    source_agent="知识库RAG中心",
                    target_agent="DeepSeek溯源问答引擎",
                    event_type="GroundedRAGQACompleted",
                    span_type="llm",
                    step_name="Grounded RAG 溯源流式生成",
                    status="retried_fallback" if meta.fallback_used else "success",
                    model_used=meta.model_used,
                    fallback_used=meta.fallback_used,
                    latency_ms=gen_ms,
                    langfuse_trace_id=lf_trace_id,
                    prompt_tokens=meta.prompt_tokens,
                    completion_tokens=meta.completion_tokens,
                    total_tokens=meta.total_tokens,
                    payload={"mode": payload.mode, "hits": len(hits), "generation_ms": gen_ms, "cached_tokens": meta.cached_tokens},
                    input_payload={"query": payload.query, "citations_count": len(hits)},
                    output_payload={"answer_preview": answer_preview, "cached_tokens": meta.cached_tokens},
                )
                yield f"data: {json.dumps({'type': 'done', 'model_used': meta.model_used, 'generation_ms': gen_ms, 'total_ms': total_ms}, ensure_ascii=False)}\n\n"
        except Exception as exc:
            await emit_dispatch_log(
                trace_id=trace_id,
                tenant_id=actor.tenant_id,
                source_agent="知识库RAG中心",
                target_agent="DeepSeek溯源问答引擎",
                event_type="GroundedRAGQAError",
                span_type="llm",
                step_name="RAG 溯源问答异常",
                status="error",
                model_used="rag-qa-pipeline",
                latency_ms=int((time.perf_counter() - t_start) * 1000),
                langfuse_trace_id=lf_trace_id,
                error_detail={"error_type": type(exc).__name__, "failed_step": "GroundedRAGQA", "error_message": str(exc)},
            )
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
