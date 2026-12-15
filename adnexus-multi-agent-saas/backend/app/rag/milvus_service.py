import asyncio
import hashlib
import logging
import math
import time
from typing import Any

import httpx
from pymilvus import (
    AnnSearchRequest,
    DataType,
    Function,
    FunctionType,
    MilvusClient,
    RRFRanker,
)

from app.core.config import settings

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 1024


def _deterministic_fallback_vector(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """当未配置硅基流动 API Key 时，生成确定性归一化向量，保证 Milvus BM25 混合集合零报错运行."""
    vals: list[float] = []
    seed = text.encode("utf-8")
    counter = 0
    while len(vals) < dim:
        digest = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        for i in range(0, len(digest), 4):
            if len(vals) >= dim:
                break
            chunk = int.from_bytes(digest[i : i + 4], "big", signed=False)
            vals.append((chunk / 2147483647.5) - 1.0)
        counter += 1
    norm = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [v / norm for v in vals]


def chunk_text(text: str, max_chars: int = 420, overlap: int = 70) -> list[str]:
    """按段落/句界优先切分文本并保留滑动重叠窗口."""
    clean = text.replace("\r\n", "\n").strip()
    if not clean:
        return []
    max_chars = max(120, int(max_chars))
    overlap = min(max(0, int(overlap)), max_chars // 2)
    if len(clean) <= max_chars:
        return [clean]

    chunks: list[str] = []
    start = 0
    n = len(clean)
    while start < n:
        hard_end = min(n, start + max_chars)
        end = hard_end
        if hard_end < n:
            search_from = start + int(max_chars * 0.65)
            window = clean[search_from:hard_end]
            for sep in ("\n\n", "\n", "。", "；", "！", "？"):
                pos = window.rfind(sep)
                if pos != -1:
                    end = search_from + pos + len(sep)
                    break
        piece = clean[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(start + 1, end - overlap)
    return chunks


def _escape_milvus_str(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"')


def _build_filter_expr(visibility_filter: str | None, category_filter: str | None) -> str:
    clauses: list[str] = []
    if visibility_filter:
        clauses.append(f'visibility == "{_escape_milvus_str(visibility_filter)}"')
    if category_filter and category_filter != "all":
        clauses.append(f'category == "{_escape_milvus_str(category_filter)}"')
    return " and ".join(clauses)


class MilvusHybridRAGService:
    def __init__(self, uri: str | None = None, collection_name: str | None = None) -> None:
        self.uri = uri or settings.MILVUS_URI
        self.collection_name = collection_name or settings.MILVUS_COLLECTION
        self._client: MilvusClient | None = None

    @property
    def client(self) -> MilvusClient:
        if self._client is None:
            self._client = MilvusClient(uri=self.uri)
        return self._client

    def ensure_collection(self) -> None:
        """初始化 Milvus 3.0 混合检索集合（Dense 1024维向量 + 内置中文 BM25 稀疏全文索引）."""
        if self.client.has_collection(self.collection_name):
            try:
                state = self.client.get_load_state(collection_name=self.collection_name)
                if str(state.get("state", "")).lower() not in ("loaded", "loadstate.loaded"):
                    self.client.load_collection(collection_name=self.collection_name)
            except Exception:
                self.client.load_collection(collection_name=self.collection_name)
            return

        schema = self.client.create_schema(auto_id=True, enable_dynamic_field=True)
        schema.add_field(field_name="id", datatype=DataType.INT64, is_primary=True, auto_id=True)
        schema.add_field(field_name="doc_id", datatype=DataType.VARCHAR, max_length=64)
        schema.add_field(field_name="doc_title", datatype=DataType.VARCHAR, max_length=256)
        schema.add_field(field_name="category", datatype=DataType.VARCHAR, max_length=64)
        schema.add_field(
            field_name="content",
            datatype=DataType.VARCHAR,
            max_length=8192,
            enable_analyzer=True,
            analyzer_params={"type": "chinese"},
        )
        schema.add_field(field_name="dense_vector", datatype=DataType.FLOAT_VECTOR, dim=EMBEDDING_DIM)
        schema.add_field(field_name="sparse_vector", datatype=DataType.SPARSE_FLOAT_VECTOR)

        bm25_fn = Function(
            name="text_bm25_fn",
            function_type=FunctionType.BM25,
            input_field_names=["content"],
            output_field_names=["sparse_vector"],
        )
        schema.add_function(bm25_fn)

        index_params = self.client.prepare_index_params()
        index_params.add_index(
            field_name="dense_vector",
            index_type="HNSW",
            metric_type="COSINE",
            params={"M": 16, "efConstruction": 128},
        )
        index_params.add_index(
            field_name="sparse_vector",
            index_type="SPARSE_INVERTED_INDEX",
            metric_type="BM25",
            params={"bm25_k1": 1.2, "bm25_b": 0.75},
        )

        self.client.create_collection(
            collection_name=self.collection_name,
            schema=schema,
            index_params=index_params,
        )
        logger.info("Created Milvus v3 collection %s with Chinese BM25 + Dense HNSW.", self.collection_name)

    def reset_collection(self) -> None:
        if self.client.has_collection(self.collection_name):
            self.client.drop_collection(self.collection_name)
        self.ensure_collection()

    def needs_metadata_upgrade(self) -> bool:
        """检查集合内既有切片是否缺少 visibility / chunk_index 等动态字段."""
        try:
            self.ensure_collection()
            rows = self.client.query(
                collection_name=self.collection_name,
                filter="id >= 0",
                output_fields=["id", "visibility", "chunk_index"],
                limit=1,
            )
            if not rows:
                return True
            first = rows[0]
            return "visibility" not in first or "chunk_index" not in first
        except Exception:
            return True

    def get_collection_overview(self) -> dict[str, Any]:
        row_count = 0
        try:
            self.ensure_collection()
            rows = self.client.query(
                collection_name=self.collection_name,
                filter="id >= 0",
                output_fields=["id"],
                limit=5000,
            )
            row_count = len(rows)
        except Exception as exc:
            logger.warning("Failed to fetch Milvus stats: %s", exc)
        return {
            "collection_name": self.collection_name,
            "embedding_dim": EMBEDDING_DIM,
            "dense_index": "HNSW (COSINE, M=16, efConstruction=128)",
            "sparse_index": "SPARSE_INVERTED_INDEX (Chinese BM25, k1=1.2, b=0.75)",
            "milvus_row_count": row_count,
        }

    async def embed_texts(
        self, texts: list[str], runtime_cfg: dict[str, Any]
    ) -> tuple[list[list[float]], str]:
        api_key = (runtime_cfg.get("siliconflow_api_key") or "").strip()
        base_url = (runtime_cfg.get("siliconflow_base_url") or settings.SILICONFLOW_BASE_URL).rstrip("/")
        model = runtime_cfg.get("embedding_model") or settings.EMBEDDING_MODEL

        if api_key and texts:
            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    resp = await client.post(
                        f"{base_url}/embeddings",
                        headers={"Authorization": f"Bearer {api_key}"},
                        json={
                            "model": model,
                            "input": texts,
                            "encoding_format": "float",
                        },
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    sorted_items = sorted(payload["data"], key=lambda x: x["index"])
                    vectors = [item["embedding"] for item in sorted_items]
                    if len(vectors) == len(texts):
                        return vectors, f"siliconflow:{model}"
            except Exception as exc:
                logger.warning("SiliconFlow Embedding fallback triggered: %s", exc)

        return [_deterministic_fallback_vector(t) for t in texts], "deterministic-fallback"

    async def rerank_documents(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        top_k: int,
        runtime_cfg: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], bool]:
        api_key = (runtime_cfg.get("siliconflow_api_key") or "").strip()
        base_url = (runtime_cfg.get("siliconflow_base_url") or settings.SILICONFLOW_BASE_URL).rstrip("/")
        model = runtime_cfg.get("rerank_model") or settings.RERANK_MODEL

        if not api_key or not candidates:
            return candidates[:top_k], False

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{base_url}/rerank",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model,
                        "query": query,
                        "documents": [c["content"] for c in candidates],
                        "top_n": min(top_k, len(candidates)),
                        "return_documents": False,
                    },
                )
                resp.raise_for_status()
                results = resp.json().get("results", [])
                reranked: list[dict[str, Any]] = []
                for item in results:
                    idx = item["index"]
                    if 0 <= idx < len(candidates):
                        doc = dict(candidates[idx])
                        doc["rerank_score"] = round(float(item.get("relevance_score", 0.0)), 4)
                        doc["reranked"] = True
                        reranked.append(doc)
                if reranked:
                    return reranked, True
        except Exception as exc:
            logger.warning("SiliconFlow Rerank fallback triggered: %s", exc)

        return candidates[:top_k], False

    def flush_collection(self) -> None:
        try:
            self.ensure_collection()
            self.client.flush(collection_name=self.collection_name)
        except Exception as exc:
            logger.debug("Milvus flush skipped/failed: %s", exc)

    async def upsert_document(
        self,
        doc_id: str,
        title: str,
        category: str,
        content: str,
        runtime_cfg: dict[str, Any],
        visibility: str = "internal",
        chunk_size: int = 420,
        chunk_overlap: int = 70,
        flush: bool = False,
    ) -> tuple[int, str]:
        self.ensure_collection()
        self.delete_document(doc_id, flush=False)

        chunks = chunk_text(content, max_chars=chunk_size, overlap=chunk_overlap)
        if not chunks:
            return 0, "empty"

        vectors, embed_source = await self.embed_texts(chunks, runtime_cfg)
        rows = [
            {
                "doc_id": doc_id,
                "doc_title": title,
                "category": category,
                "visibility": visibility,
                "chunk_index": idx,
                "content": chunk,
                "dense_vector": vec,
            }
            for idx, (chunk, vec) in enumerate(zip(chunks, vectors, strict=True))
        ]
        self.client.insert(collection_name=self.collection_name, data=rows)
        if flush:
            self.flush_collection()
        return len(rows), embed_source

    def delete_document(self, doc_id: str, flush: bool = False) -> None:
        self.ensure_collection()
        try:
            self.client.delete(
                collection_name=self.collection_name,
                filter=f'doc_id == "{_escape_milvus_str(doc_id)}"',
            )
            if flush:
                self.flush_collection()
        except Exception as exc:
            logger.debug("Milvus delete_document skipped/failed for %s: %s", doc_id, exc)

    def list_document_chunks(self, doc_id: str) -> list[dict[str, Any]]:
        self.ensure_collection()
        try:
            rows = self.client.query(
                collection_name=self.collection_name,
                filter=f'doc_id == "{_escape_milvus_str(doc_id)}"',
                output_fields=["id", "doc_id", "doc_title", "category", "content", "chunk_index", "visibility"],
                limit=200,
            )
        except Exception as exc:
            logger.warning("Milvus list_document_chunks failed for %s: %s", doc_id, exc)
            return []

        rows_sorted = sorted(rows, key=lambda r: (int(r.get("chunk_index", 0) or 0), int(r.get("id", 0) or 0)))
        return [
            {
                "milvus_id": str(r.get("id", "")),
                "chunk_index": int(r.get("chunk_index", idx) if r.get("chunk_index") is not None else idx),
                "char_count": len(r.get("content", "")),
                "content": r.get("content", ""),
                "visibility": r.get("visibility", "internal"),
            }
            for idx, r in enumerate(rows_sorted)
        ]

    def _hit_to_candidate(
        self,
        hit: dict[str, Any],
        coarse_rank: int,
        dense_ranks: dict[Any, tuple[int, float]],
        bm25_ranks: dict[Any, tuple[int, float]],
        score_field: str = "rrf_score",
    ) -> dict[str, Any]:
        hid = hit.get("id")
        entity = hit.get("entity", {})
        dist = round(float(hit.get("distance", 0.0)), 4)
        d_info = dense_ranks.get(hid)
        b_info = bm25_ranks.get(hid)
        chunk_idx = entity.get("chunk_index")
        return {
            "id": hid,
            "doc_id": entity.get("doc_id", ""),
            "doc_title": entity.get("doc_title", ""),
            "category": entity.get("category", ""),
            "visibility": entity.get("visibility", "internal"),
            "chunk_index": int(chunk_idx) if chunk_idx is not None else 0,
            "content": entity.get("content", ""),
            "rrf_score": dist if score_field == "rrf_score" else 0.0,
            "dense_rank": d_info[0] if d_info else None,
            "dense_score": d_info[1] if d_info else None,
            "bm25_rank": b_info[0] if b_info else None,
            "bm25_score": b_info[1] if b_info else None,
            "coarse_rank": coarse_rank,
            "final_rank": coarse_rank,
            "rank_delta": 0,
            "rerank_score": None,
            "reranked": False,
            "es_rank": None,
            "es_score": None,
            "highlights": [],
        }

    async def diagnostic_retrieve(
        self,
        query: str,
        runtime_cfg: dict[str, Any],
        mode: str = "hybrid_rerank",
        top_k: int = 5,
        visibility_filter: str | None = None,
        category_filter: str | None = None,
        precomputed_embed: tuple[list[float], str, float] | None = None,
    ) -> dict[str, Any]:
        """白盒诊断检索：支持 6 种检索模式（含 ES 倒排 & ES+Milvus 跨引擎异构 RRF+Rerank）及自动优雅降级."""
        from app.rag.es_service import es_service

        self.ensure_collection()
        valid_modes = {
            "hybrid_rerank",
            "hybrid_rrf",
            "dense_only",
            "bm25_only",
            "es_bm25",
            "es_milvus_hybrid_rerank",
        }
        if mode not in valid_modes:
            mode = "hybrid_rerank"

        output_fields = ["doc_id", "doc_title", "category", "content", "chunk_index", "visibility"]
        filter_expr = _build_filter_expr(visibility_filter, category_filter)
        recall_limit = max(top_k * 3, 12)

        t_total_start = time.perf_counter()

        # 独立分支 1：纯 Elasticsearch 倒排（Title^3 + 短语提权 + Highlight + Terms Agg）
        if mode == "es_bm25":
            t_es = time.perf_counter()
            es_res = await es_service.search_knowledge_chunks(
                query,
                top_k=recall_limit,
                visibility_filter=visibility_filter,
                category_filter=category_filter,
            )
            recall_ms = round((time.perf_counter() - t_es) * 1000, 1)
            if not es_res.get("online"):
                fb = await self.diagnostic_retrieve(
                    query=query,
                    runtime_cfg=runtime_cfg,
                    mode="bm25_only",
                    top_k=top_k,
                    visibility_filter=visibility_filter,
                    category_filter=category_filter,
                )
                fb["mode"] = "es_bm25"
                fb["es_online"] = False
                fb["es_fallback"] = True
                return fb

            es_hits_raw = es_res.get("hits") or []
            candidates = [
                {
                    "id": h.get("es_id"),
                    "doc_id": h["doc_id"],
                    "doc_title": h["doc_title"],
                    "category": h["category"],
                    "visibility": h["visibility"],
                    "chunk_index": h["chunk_index"],
                    "content": h["content"],
                    "rrf_score": 0.0,
                    "dense_rank": None,
                    "dense_score": None,
                    "bm25_rank": None,
                    "bm25_score": None,
                    "es_rank": h["es_rank"],
                    "es_score": h["es_score"],
                    "highlights": h.get("highlights") or [],
                    "coarse_rank": h["es_rank"],
                    "final_rank": h["es_rank"],
                    "rank_delta": 0,
                    "rerank_score": None,
                    "reranked": False,
                }
                for h in es_hits_raw
            ]
            final_hits = [dict(c) for c in candidates[:top_k]]
            for f_idx, hit in enumerate(final_hits, start=1):
                hit["final_rank"] = f_idx
                hit["rank_delta"] = 0

            total_ms = round((time.perf_counter() - t_total_start) * 1000, 1)
            return {
                "query": query,
                "mode": "es_bm25",
                "embed_source": "es-cjk-standard-bm25",
                "rerank_used": False,
                "recall_count": len(candidates),
                "dense_recall_count": 0,
                "bm25_recall_count": 0,
                "es_recall_count": len(candidates),
                "es_online": True,
                "es_fallback": False,
                "category_buckets": es_res.get("category_buckets") or [],
                "timings": {
                    "embed_ms": 0.0,
                    "recall_ms": recall_ms,
                    "rerank_ms": 0.0,
                    "total_ms": total_ms,
                },
                "hits": final_hits,
            }

        # Stage 1: Embedding（除纯 BM25 / ES BM25 外）
        embed_ms = 0.0
        embed_source = "bm25-lexical-only"
        query_vec: list[float] | None = None
        if mode != "bm25_only":
            if precomputed_embed is not None:
                query_vec, embed_source, embed_ms = precomputed_embed
            else:
                t_emb = time.perf_counter()
                vecs, embed_source = await self.embed_texts([query], runtime_cfg)
                query_vec = vecs[0]
                embed_ms = round((time.perf_counter() - t_emb) * 1000, 1)

        # 独立分支 2：ES 倒排 ⊕ Milvus Dense HNSW 跨引擎 RRF 融合 + Cross-Encoder 精排
        if mode == "es_milvus_hybrid_rerank" and query_vec is not None:
            t_rec = time.perf_counter()

            def _run_milvus_dense():
                return self.client.search(
                    collection_name=self.collection_name,
                    data=[query_vec],
                    anns_field="dense_vector",
                    filter=filter_expr,
                    search_params={"metric_type": "COSINE", "params": {"ef": 64}},
                    limit=recall_limit,
                    output_fields=output_fields,
                )

            d_res, es_res = await asyncio.gather(
                asyncio.to_thread(_run_milvus_dense),
                es_service.search_knowledge_chunks(
                    query,
                    top_k=recall_limit,
                    visibility_filter=visibility_filter,
                    category_filter=category_filter,
                ),
            )
            recall_ms = round((time.perf_counter() - t_rec) * 1000, 1)

            if not es_res.get("online"):
                fb = await self.diagnostic_retrieve(
                    query=query,
                    runtime_cfg=runtime_cfg,
                    mode="hybrid_rerank",
                    top_k=top_k,
                    visibility_filter=visibility_filter,
                    category_filter=category_filter,
                    precomputed_embed=(query_vec, embed_source, embed_ms),
                )
                fb["mode"] = "es_milvus_hybrid_rerank"
                fb["es_online"] = False
                fb["es_fallback"] = True
                return fb

            dense_raw = list(d_res[0]) if d_res else []
            es_hits_raw = es_res.get("hits") or []
            fused_map: dict[tuple[str, int], dict[str, Any]] = {}
            rrf_k = 60

            for d_rank, hit in enumerate(dense_raw, start=1):
                entity = hit.get("entity") or {}
                d_id = str(entity.get("doc_id", ""))
                c_idx = int(entity.get("chunk_index", 0) or 0)
                key = (d_id, c_idx)
                d_score = round(float(hit.get("distance", 0.0)), 4)
                entry = fused_map.get(key)
                if entry is None:
                    entry = {
                        "id": hit.get("id"),
                        "doc_id": d_id,
                        "doc_title": str(entity.get("doc_title", "")),
                        "category": str(entity.get("category", "")),
                        "visibility": str(entity.get("visibility", "internal")),
                        "chunk_index": c_idx,
                        "content": str(entity.get("content", "")),
                        "rrf_score": 0.0,
                        "dense_rank": d_rank,
                        "dense_score": d_score,
                        "bm25_rank": None,
                        "bm25_score": None,
                        "es_rank": None,
                        "es_score": None,
                        "highlights": [],
                        "coarse_rank": d_rank,
                        "final_rank": d_rank,
                        "rank_delta": 0,
                        "rerank_score": None,
                        "reranked": False,
                    }
                    fused_map[key] = entry
                entry["rrf_score"] += 1.0 / (rrf_k + d_rank)

            for e_hit in es_hits_raw:
                d_id = str(e_hit.get("doc_id", ""))
                c_idx = int(e_hit.get("chunk_index", 0) or 0)
                key = (d_id, c_idx)
                e_rank = int(e_hit["es_rank"])
                entry = fused_map.get(key)
                if entry is None:
                    entry = {
                        "id": e_hit.get("es_id"),
                        "doc_id": d_id,
                        "doc_title": e_hit["doc_title"],
                        "category": e_hit["category"],
                        "visibility": e_hit["visibility"],
                        "chunk_index": c_idx,
                        "content": e_hit["content"],
                        "rrf_score": 0.0,
                        "dense_rank": None,
                        "dense_score": None,
                        "bm25_rank": None,
                        "bm25_score": None,
                        "es_rank": e_rank,
                        "es_score": e_hit["es_score"],
                        "highlights": e_hit.get("highlights") or [],
                        "coarse_rank": e_rank,
                        "final_rank": e_rank,
                        "rank_delta": 0,
                        "rerank_score": None,
                        "reranked": False,
                    }
                    fused_map[key] = entry
                else:
                    entry["es_rank"] = e_rank
                    entry["es_score"] = e_hit["es_score"]
                    entry["highlights"] = e_hit.get("highlights") or []
                entry["rrf_score"] += 1.0 / (rrf_k + e_rank)

            candidates = sorted(fused_map.values(), key=lambda x: x["rrf_score"], reverse=True)[:recall_limit]
            for idx, cand in enumerate(candidates, start=1):
                cand["rrf_score"] = round(float(cand["rrf_score"]), 4)
                cand["coarse_rank"] = idx

            t_rr = time.perf_counter()
            final_hits, rerank_used = (
                await self.rerank_documents(query, candidates, top_k, runtime_cfg)
                if candidates
                else ([], False)
            )
            rerank_ms = round((time.perf_counter() - t_rr) * 1000, 1)
            for f_idx, hit in enumerate(final_hits, start=1):
                coarse_rank = int(hit.get("coarse_rank") or f_idx)
                hit["final_rank"] = f_idx
                hit["rank_delta"] = coarse_rank - f_idx

            total_ms = round((time.perf_counter() - t_total_start) * 1000, 1)
            return {
                "query": query,
                "mode": "es_milvus_hybrid_rerank",
                "embed_source": embed_source,
                "rerank_used": rerank_used,
                "recall_count": len(candidates),
                "dense_recall_count": len(dense_raw),
                "bm25_recall_count": 0,
                "es_recall_count": len(es_hits_raw),
                "es_online": True,
                "es_fallback": False,
                "category_buckets": es_res.get("category_buckets") or [],
                "timings": {
                    "embed_ms": embed_ms,
                    "recall_ms": recall_ms,
                    "rerank_ms": rerank_ms,
                    "total_ms": total_ms,
                },
                "hits": final_hits,
            }

        # Stage 2: Milvus Recall (Dense / BM25 / RRF Hybrid)
        t_rec = time.perf_counter()
        dense_ranks: dict[Any, tuple[int, float]] = {}
        bm25_ranks: dict[Any, tuple[int, float]] = {}
        dense_raw: list[dict[str, Any]] = []
        bm25_raw: list[dict[str, Any]] = []

        if mode != "bm25_only" and query_vec is not None:
            d_res = self.client.search(
                collection_name=self.collection_name,
                data=[query_vec],
                anns_field="dense_vector",
                filter=filter_expr,
                search_params={"metric_type": "COSINE", "params": {"ef": 64}},
                limit=recall_limit,
                output_fields=output_fields,
            )
            dense_raw = list(d_res[0]) if d_res else []
            for rank_idx, h in enumerate(dense_raw, start=1):
                dense_ranks[h.get("id")] = (rank_idx, round(float(h.get("distance", 0.0)), 4))

        if mode != "dense_only":
            b_res = self.client.search(
                collection_name=self.collection_name,
                data=[query],
                anns_field="sparse_vector",
                filter=filter_expr,
                search_params={"metric_type": "BM25", "params": {"drop_ratio_search": 0.1}},
                limit=recall_limit,
                output_fields=output_fields,
            )
            bm25_raw = list(b_res[0]) if b_res else []
            for rank_idx, h in enumerate(bm25_raw, start=1):
                bm25_ranks[h.get("id")] = (rank_idx, round(float(h.get("distance", 0.0)), 4))

        candidates: list[dict[str, Any]] = []
        if mode == "dense_only":
            candidates = [
                self._hit_to_candidate(h, idx, dense_ranks, bm25_ranks, score_field="dense")
                for idx, h in enumerate(dense_raw, start=1)
            ]
        elif mode == "bm25_only":
            candidates = [
                self._hit_to_candidate(h, idx, dense_ranks, bm25_ranks, score_field="bm25")
                for idx, h in enumerate(bm25_raw, start=1)
            ]
        else:
            req_kwargs: dict[str, Any] = {"expr": filter_expr} if filter_expr else {}
            dense_req = AnnSearchRequest(
                data=[query_vec],
                anns_field="dense_vector",
                param={"metric_type": "COSINE", "params": {"ef": 64}},
                limit=recall_limit,
                **req_kwargs,
            )
            bm25_req = AnnSearchRequest(
                data=[query],
                anns_field="sparse_vector",
                param={"metric_type": "BM25", "params": {"drop_ratio_search": 0.1}},
                limit=recall_limit,
                **req_kwargs,
            )
            h_res = self.client.hybrid_search(
                collection_name=self.collection_name,
                reqs=[dense_req, bm25_req],
                ranker=RRFRanker(k=60),
                limit=recall_limit,
                output_fields=output_fields,
            )
            if h_res:
                candidates = [
                    self._hit_to_candidate(h, idx, dense_ranks, bm25_ranks, score_field="rrf_score")
                    for idx, h in enumerate(h_res[0], start=1)
                ]

        recall_ms = round((time.perf_counter() - t_rec) * 1000, 1)

        # Stage 3: Cross-Encoder Rerank
        rerank_ms = 0.0
        rerank_used = False
        if mode == "hybrid_rerank" and candidates:
            t_rr = time.perf_counter()
            final_hits, rerank_used = await self.rerank_documents(query, candidates, top_k, runtime_cfg)
            rerank_ms = round((time.perf_counter() - t_rr) * 1000, 1)
        else:
            final_hits = [dict(c) for c in candidates[:top_k]]

        for final_idx, hit in enumerate(final_hits, start=1):
            coarse_rank = int(hit.get("coarse_rank") or final_idx)
            hit["final_rank"] = final_idx
            hit["rank_delta"] = coarse_rank - final_idx

        total_ms = round((time.perf_counter() - t_total_start) * 1000, 1)
        return {
            "query": query,
            "mode": mode,
            "embed_source": embed_source,
            "rerank_used": rerank_used,
            "recall_count": len(candidates),
            "dense_recall_count": len(dense_raw),
            "bm25_recall_count": len(bm25_raw),
            "es_recall_count": 0,
            "es_online": False,
            "es_fallback": False,
            "category_buckets": [],
            "timings": {
                "embed_ms": embed_ms,
                "recall_ms": recall_ms,
                "rerank_ms": rerank_ms,
                "total_ms": total_ms,
            },
            "hits": final_hits,
        }

    async def compare_strategies(
        self,
        query: str,
        runtime_cfg: dict[str, Any],
        top_k: int = 3,
        visibility_filter: str | None = None,
        category_filter: str | None = None,
    ) -> dict[str, Any]:
        """并发语义下的 6 路多引擎消融对比：复用单次 Query Embedding 对比 Milvus 4 路 + ES 倒排 + ES/Milvus 跨引擎精排."""
        t0 = time.perf_counter()
        vecs, embed_source = await self.embed_texts([query], runtime_cfg)
        embed_ms = round((time.perf_counter() - t0) * 1000, 1)
        precomputed = (vecs[0], embed_source, embed_ms)

        strategies: list[dict[str, Any]] = []
        strategy_defs = [
            ("dense_only", "仅 bge-m3 稠密向量", "Milvus HNSW 纯粹语义相似度（COSINE）"),
            ("bm25_only", "仅 Milvus BM25 全文", "向量库内置中文稀疏 BM25 匹配"),
            ("es_bm25", "仅 Elasticsearch 倒排", "ES 8.17 Title^3 + 短语提权 + 高亮"),
            ("hybrid_rrf", "Milvus RRF 混合粗排", "Dense + Milvus BM25 双路 RRF(k=60)"),
            ("hybrid_rerank", "Milvus 混合 + Rerank 精排", "Milvus 双路 RRF + bge-reranker-v2-m3 精排"),
            ("es_milvus_hybrid_rerank", "ES+Milvus 跨引擎异构 + Rerank", "ES 倒排 ⊕ Milvus Dense → RRF → Rerank"),
        ]
        es_online = False
        category_buckets: list[dict[str, Any]] = []
        for mode_key, label, subtitle in strategy_defs:
            res = await self.diagnostic_retrieve(
                query=query,
                runtime_cfg=runtime_cfg,
                mode=mode_key,
                top_k=top_k,
                visibility_filter=visibility_filter,
                category_filter=category_filter,
                precomputed_embed=precomputed if mode_key not in ("bm25_only", "es_bm25") else None,
            )
            if res.get("es_online"):
                es_online = True
            if res.get("category_buckets") and not category_buckets:
                category_buckets = res["category_buckets"]
            strategies.append(
                {
                    "mode": mode_key,
                    "label": label,
                    "subtitle": subtitle,
                    "embed_source": res["embed_source"],
                    "rerank_used": res["rerank_used"],
                    "es_online": res.get("es_online", False),
                    "es_fallback": res.get("es_fallback", False),
                    "recall_count": res["recall_count"],
                    "timings": res["timings"],
                    "hits": res["hits"],
                }
            )

        return {
            "query": query,
            "embed_ms": embed_ms,
            "embed_source": embed_source,
            "es_online": es_online,
            "category_buckets": category_buckets,
            "strategies": strategies,
        }

    async def hybrid_retrieve_and_rerank(
        self,
        query: str,
        runtime_cfg: dict[str, Any],
        top_k: int = 5,
    ) -> dict[str, Any]:
        """两阶段混合 RAG：Milvus (Dense + 中文BM25 RRF粗排) -> BAAI/bge-reranker-v2-m3 精排."""
        return await self.diagnostic_retrieve(
            query=query,
            runtime_cfg=runtime_cfg,
            mode="hybrid_rerank",
            top_k=top_k,
        )


milvus_rag = MilvusHybridRAGService()
