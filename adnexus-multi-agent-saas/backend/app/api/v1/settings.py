import time
import uuid
from decimal import Decimal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentActor, get_current_actor, write_audit_log
from app.core.database import get_admin_db
from app.core.llm_gateway import build_chat_model
from app.core.runtime_config import get_runtime_settings
from app.models.ad_ops import PricingPolicy
from app.models.agent import KnowledgeDocument, SystemRuleConfig
from app.models.tenant import AuditLog, Tenant
from app.rag.milvus_service import milvus_rag

router = APIRouter(prefix="/settings", tags=["知识库与系统规则配置"])


def _mask_key(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "***"
    return f"{s[:4]}...{s[-4:]}"


class LLMConfigUpdate(BaseModel):
    llm_primary_base_url: str | None = None
    llm_primary_api_key: str | None = None
    llm_primary_model: str | None = None
    llm_fallback_base_url: str | None = None
    llm_fallback_api_key: str | None = None
    llm_fallback_model: str | None = None
    siliconflow_base_url: str | None = None
    siliconflow_api_key: str | None = None
    embedding_model: str | None = None
    rerank_model: str | None = None
    feishu_webhook_url: str | None = None


class RulesUpdate(BaseModel):
    sales_prompt: str
    empty_spend_threshold: float
    cvr_drop_ratio_threshold: float
    deduction_rate_threshold: float
    renewal_warning_days: int


class KnowledgeCreate(BaseModel):
    title: str
    category: str
    content: str


class KnowledgeSearchRequest(BaseModel):
    query: str
    top_k: int = 5


class PricingUpdate(BaseModel):
    standard_quote: float
    bd_limit_quote: float
    channel_floor_quote: float
    min_daily_budget: float
    settlement_cycle: str
    notes: str


@router.get("/overview")
async def get_settings_overview(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    cfg = await get_runtime_settings(db)
    docs = (await db.execute(select(KnowledgeDocument).order_by(desc(KnowledgeDocument.created_at)))).scalars().all()
    policies = (await db.execute(select(PricingPolicy).order_by(PricingPolicy.product_category))).scalars().all()
    tenants = (await db.execute(select(Tenant).order_by(Tenant.created_at))).scalars().all()
    audits = (await db.execute(select(AuditLog).order_by(desc(AuditLog.created_at)).limit(40))).scalars().all()

    return {
        "is_internal": actor.is_internal,
        "llm_config": {
            "llm_primary_base_url": cfg["llm_primary_base_url"],
            "llm_primary_api_key_masked": _mask_key(cfg["llm_primary_api_key"]),
            "llm_primary_configured": bool(cfg["llm_primary_api_key"]),
            "llm_primary_model": cfg["llm_primary_model"],
            "llm_fallback_base_url": cfg["llm_fallback_base_url"],
            "llm_fallback_api_key_masked": _mask_key(cfg["llm_fallback_api_key"]),
            "llm_fallback_configured": bool(cfg["llm_fallback_api_key"]),
            "llm_fallback_model": cfg["llm_fallback_model"],
            "siliconflow_base_url": cfg["siliconflow_base_url"],
            "siliconflow_api_key_masked": _mask_key(cfg["siliconflow_api_key"]),
            "siliconflow_configured": bool(cfg["siliconflow_api_key"]),
            "embedding_model": cfg["embedding_model"],
            "rerank_model": cfg["rerank_model"],
            "feishu_webhook_url": cfg["feishu_webhook_url"],
        },
        "sales_prompt": cfg["sales_prompt"],
        "thresholds": cfg["thresholds"],
        "knowledge_docs": [
            {
                "id": str(d.id),
                "title": d.title,
                "category": d.category,
                "content": d.content,
                "chunk_count": d.chunk_count,
                "milvus_synced": d.milvus_synced,
                "created_at": d.created_at.isoformat(),
            }
            for d in docs
        ],
        "pricing_policies": [
            {
                "id": str(p.id),
                "product_category": p.product_category,
                "billing_mode": p.billing_mode,
                "standard_quote": float(p.standard_quote),
                "bd_limit_quote": float(p.bd_limit_quote),
                "channel_floor_quote": float(p.channel_floor_quote),
                "min_daily_budget": float(p.min_daily_budget),
                "settlement_cycle": p.settlement_cycle,
                "notes": p.notes,
            }
            for p in policies
        ],
        "tenants": [
            {
                "id": str(t.id),
                "name": t.name,
                "code": t.code,
                "plan_tier": t.plan_tier,
                "monthly_quota_chats": t.monthly_quota_chats,
                "used_chats": t.used_chats,
                "is_active": t.is_active,
            }
            for t in tenants
        ]
        if actor.is_internal
        else [],
        "audit_logs": [
            {
                "id": str(a.id),
                "actor_name": a.actor_name,
                "actor_role": a.actor_role,
                "action": a.action,
                "resource_type": a.resource_type,
                "resource_id": a.resource_id,
                "detail": a.detail,
                "created_at": a.created_at.isoformat(),
            }
            for a in audits
            if actor.is_internal or a.tenant_id == actor.tenant_id
        ],
    }


@router.put("/llm-config")
async def update_llm_config(
    payload: LLMConfigUpdate,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅管理员/商务可修改模型连接配置")
    row = (
        await db.execute(select(SystemRuleConfig).where(SystemRuleConfig.config_key == "llm_config"))
    ).scalar_one_or_none()
    if row is None:
        row = SystemRuleConfig(config_key="llm_config", category="llm", label="模型配置", value_json={})
        db.add(row)

    cur = dict(row.value_json or {})
    for k, v in payload.model_dump().items():
        if v is not None and v.strip() != "":
            cur[k] = v.strip()
    row.value_json = cur
    await write_audit_log(db, actor, "UPDATE_LLM_CONFIG", "system_rule_config", "llm_config")
    await db.commit()
    return {"status": "saved"}


@router.post("/test-llm")
async def test_llm_connectivity(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    cfg = await get_runtime_settings(db)
    results: dict[str, dict] = {}

    if cfg.get("llm_primary_api_key"):
        t0 = time.perf_counter()
        try:
            llm = build_chat_model(cfg["llm_primary_base_url"], cfg["llm_primary_api_key"], cfg["llm_primary_model"], timeout=12.0)
            res = await llm.ainvoke("请回复OK")
            results["primary_llm"] = {
                "ok": True,
                "model": cfg["llm_primary_model"],
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "reply": str(res.content)[:40],
            }
        except Exception as exc:
            results["primary_llm"] = {"ok": False, "error": str(exc)}
    else:
        results["primary_llm"] = {"ok": False, "error": "未配置主模型 API Key"}

    if cfg.get("siliconflow_api_key"):
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                r = await client.post(
                    f"{cfg['siliconflow_base_url'].rstrip('/')}/embeddings",
                    headers={"Authorization": f"Bearer {cfg['siliconflow_api_key']}"},
                    json={"model": cfg["embedding_model"], "input": ["AdNexus测试"], "encoding_format": "float"},
                )
                r.raise_for_status()
            results["siliconflow_embedding"] = {
                "ok": True,
                "model": cfg["embedding_model"],
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            results["siliconflow_embedding"] = {"ok": False, "error": str(exc)}
    else:
        results["siliconflow_embedding"] = {"ok": False, "error": "未配置硅基流动 API Key"}

    return results


@router.post("/rebuild-milvus")
async def rebuild_milvus_index(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="无权重建向量索引")
    cfg = await get_runtime_settings(db)
    milvus_rag.reset_collection()
    docs = (await db.execute(select(KnowledgeDocument))).scalars().all()
    embed_source = "none"
    for d in docs:
        cnt, embed_source = await milvus_rag.upsert_document(
            str(d.id),
            d.title,
            d.category,
            d.content,
            cfg,
            visibility=d.visibility,
            chunk_size=d.chunk_size,
            chunk_overlap=d.chunk_overlap,
            flush=False,
        )
        d.chunk_count = cnt
        d.milvus_synced = True
    if docs:
        milvus_rag.flush_collection()
    await write_audit_log(db, actor, "REBUILD_MILVUS_INDEX", "knowledge", "all", {"embed_source": embed_source})
    await db.commit()
    return {"rebuilt_docs": len(docs), "embed_source": embed_source}


@router.post("/knowledge")
async def add_knowledge_doc(
    payload: KnowledgeCreate,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部团队可维护知识库")
    cfg = await get_runtime_settings(db)
    doc = KnowledgeDocument(title=payload.title, category=payload.category, content=payload.content)
    db.add(doc)
    await db.flush()
    chunks, embed_source = await milvus_rag.upsert_document(
        str(doc.id), doc.title, doc.category, doc.content, cfg
    )
    doc.chunk_count = chunks
    doc.milvus_synced = True
    await write_audit_log(db, actor, "ADD_KNOWLEDGE_DOC", "knowledge_document", str(doc.id), {"title": doc.title})
    await db.commit()
    return {"id": str(doc.id), "chunks": chunks, "embed_source": embed_source}


@router.post("/knowledge/search-test")
async def search_knowledge_sandbox(
    payload: KnowledgeSearchRequest,
    db: AsyncSession = Depends(get_admin_db),
):
    cfg = await get_runtime_settings(db)
    return await milvus_rag.hybrid_retrieve_and_rerank(payload.query, cfg, top_k=payload.top_k)


@router.put("/rules")
async def update_business_rules(
    payload: RulesUpdate,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部团队可修改业务规则")

    p_row = (
        await db.execute(select(SystemRuleConfig).where(SystemRuleConfig.config_key == "sales_agent_prompt"))
    ).scalar_one_or_none()
    if p_row:
        p_row.value_json = {"prompt": payload.sales_prompt}

    t_row = (
        await db.execute(select(SystemRuleConfig).where(SystemRuleConfig.config_key == "monitor_thresholds"))
    ).scalar_one_or_none()
    if t_row:
        t_row.value_json = {
            "empty_spend_threshold": payload.empty_spend_threshold,
            "cvr_drop_ratio_threshold": payload.cvr_drop_ratio_threshold,
            "deduction_rate_threshold": payload.deduction_rate_threshold,
            "renewal_warning_days": payload.renewal_warning_days,
        }

    await write_audit_log(db, actor, "UPDATE_BUSINESS_RULES", "system_rule_config", "rules")
    await db.commit()
    return {"status": "updated"}


@router.put("/pricing/{policy_id}")
async def update_pricing_policy(
    policy_id: uuid.UUID,
    payload: PricingUpdate,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部团队可修改刊例底价")
    p = (await db.execute(select(PricingPolicy).where(PricingPolicy.id == policy_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail="刊例策略不存在")
    p.standard_quote = Decimal(str(payload.standard_quote))
    p.bd_limit_quote = Decimal(str(payload.bd_limit_quote))
    p.channel_floor_quote = Decimal(str(payload.channel_floor_quote))
    p.min_daily_budget = Decimal(str(payload.min_daily_budget))
    p.settlement_cycle = payload.settlement_cycle
    p.notes = payload.notes
    await write_audit_log(db, actor, "UPDATE_PRICING_POLICY", "pricing_policy", str(p.id), {"category": p.product_category})
    await db.commit()
    return {"id": str(p.id), "updated": True}
