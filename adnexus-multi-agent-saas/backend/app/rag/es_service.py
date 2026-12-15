import json
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.agent import ChatMessage, ChatSession, KnowledgeDocument

logger = logging.getLogger(__name__)

KNOWLEDGE_INDEX_BODY: dict[str, Any] = {
    "settings": {
        "number_of_shards": 1,
        "number_of_replicas": 0,
    },
    "mappings": {
        "properties": {
            "doc_id": {"type": "keyword"},
            "doc_title": {
                "type": "text",
                "analyzer": "cjk",
                "fields": {
                    "std": {"type": "text", "analyzer": "standard"},
                    "keyword": {"type": "keyword"},
                },
            },
            "category": {"type": "keyword"},
            "visibility": {"type": "keyword"},
            "chunk_index": {"type": "integer"},
            "content": {
                "type": "text",
                "analyzer": "cjk",
                "fields": {
                    "std": {"type": "text", "analyzer": "standard"},
                },
            },
            "updated_at": {"type": "date"},
        }
    },
}

CHAT_INDEX_BODY: dict[str, Any] = {
    "settings": {
        "number_of_shards": 1,
        "number_of_replicas": 0,
    },
    "mappings": {
        "properties": {
            "message_id": {"type": "keyword"},
            "session_id": {"type": "keyword"},
            "tenant_id": {"type": "keyword"},
            "session_title": {
                "type": "text",
                "analyzer": "cjk",
                "fields": {
                    "std": {"type": "text", "analyzer": "standard"},
                    "keyword": {"type": "keyword"},
                },
            },
            "sender_type": {"type": "keyword"},
            "sender_name": {"type": "keyword"},
            "status": {"type": "keyword"},
            "content": {
                "type": "text",
                "analyzer": "cjk",
                "fields": {
                    "std": {"type": "text", "analyzer": "standard"},
                },
            },
            "created_at": {"type": "date"},
        }
    },
}


def _collect_highlights(highlight_obj: dict[str, Any] | None, field_order: tuple[str, ...]) -> list[str]:
    if not isinstance(highlight_obj, dict):
        return []
    snippets: list[str] = []
    seen: set[str] = set()
    for field in field_order:
        vals = highlight_obj.get(field)
        if isinstance(vals, list):
            for v in vals:
                s = str(v).strip()
                if s and s not in seen:
                    seen.add(s)
                    snippets.append(s)
    return snippets


class ElasticsearchService:
    """基于官方 Elasticsearch 8.17 REST API 的轻量异步客户端（免 IK 插件 cjk+standard 混排 + 自动优雅降级）."""

    def __init__(
        self,
        base_url: str | None = None,
        knowledge_index: str | None = None,
        chat_index: str | None = None,
    ) -> None:
        self.base_url = (base_url or settings.ELASTICSEARCH_URL).rstrip("/")
        self.knowledge_index = knowledge_index or settings.ES_KNOWLEDGE_INDEX
        self.chat_index = chat_index or settings.ES_CHAT_INDEX

    def _client(self, timeout: float = 5.0) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, timeout=timeout)

    async def ping(self) -> bool:
        if not settings.ELASTICSEARCH_ENABLED:
            return False
        try:
            async with self._client(timeout=2.0) as client:
                resp = await client.get("/_cluster/health", params={"wait_for_status": "yellow", "timeout": "1s"})
                return resp.status_code == 200
        except Exception:
            return False

    async def _count_index(self, client: httpx.AsyncClient, index_name: str) -> int:
        try:
            resp = await client.get(f"/{index_name}/_count")
            if resp.status_code == 200:
                return int(resp.json().get("count", 0))
        except Exception:
            pass
        return 0

    async def get_overview(self) -> dict[str, Any]:
        if not settings.ELASTICSEARCH_ENABLED:
            return {
                "online": False,
                "cluster_status": "disabled",
                "version": None,
                "knowledge_index": self.knowledge_index,
                "knowledge_doc_count": 0,
                "chat_index": self.chat_index,
                "chat_doc_count": 0,
            }
        try:
            async with self._client(timeout=3.0) as client:
                root_resp = await client.get("/")
                health_resp = await client.get("/_cluster/health")
                if root_resp.status_code != 200 or health_resp.status_code != 200:
                    raise RuntimeError("ES health probe failed")
                version = root_resp.json().get("version", {}).get("number")
                cluster_status = health_resp.json().get("status", "unknown")
                k_count = await self._count_index(client, self.knowledge_index)
                c_count = await self._count_index(client, self.chat_index)
                return {
                    "online": True,
                    "cluster_status": cluster_status,
                    "version": version,
                    "knowledge_index": self.knowledge_index,
                    "knowledge_doc_count": k_count,
                    "chat_index": self.chat_index,
                    "chat_doc_count": c_count,
                }
        except Exception as exc:
            logger.debug("Elasticsearch overview unavailable: %s", exc)
            return {
                "online": False,
                "cluster_status": "offline",
                "version": None,
                "knowledge_index": self.knowledge_index,
                "knowledge_doc_count": 0,
                "chat_index": self.chat_index,
                "chat_doc_count": 0,
            }

    async def _ensure_single_index(self, client: httpx.AsyncClient, index_name: str, body: dict[str, Any]) -> None:
        head = await client.head(f"/{index_name}")
        if head.status_code == 200:
            return
        resp = await client.put(f"/{index_name}", json=body)
        if resp.status_code not in (200, 201):
            err_text = resp.text
            if "resource_already_exists_exception" not in err_text:
                resp.raise_for_status()

    async def ensure_indices(self) -> bool:
        if not settings.ELASTICSEARCH_ENABLED:
            return False
        try:
            async with self._client(timeout=5.0) as client:
                await self._ensure_single_index(client, self.knowledge_index, KNOWLEDGE_INDEX_BODY)
                await self._ensure_single_index(client, self.chat_index, CHAT_INDEX_BODY)
            return True
        except Exception as exc:
            logger.warning("Elasticsearch ensure_indices failed: %s", exc)
            return False

    async def reset_knowledge_index(self) -> bool:
        if not settings.ELASTICSEARCH_ENABLED:
            return False
        try:
            async with self._client(timeout=6.0) as client:
                await client.delete(f"/{self.knowledge_index}")
                await self._ensure_single_index(client, self.knowledge_index, KNOWLEDGE_INDEX_BODY)
            return True
        except Exception as exc:
            logger.warning("Elasticsearch reset_knowledge_index failed: %s", exc)
            return False

    async def _bulk_upsert(
        self,
        client: httpx.AsyncClient,
        index_name: str,
        records: list[tuple[str, dict[str, Any]]],
        *,
        refresh: bool = True,
    ) -> int:
        if not records:
            return 0
        lines: list[str] = []
        for es_id, doc in records:
            lines.append(json.dumps({"index": {"_index": index_name, "_id": es_id}}, ensure_ascii=False))
            lines.append(json.dumps(doc, ensure_ascii=False, default=str))
        ndjson = "\n".join(lines) + "\n"
        resp = await client.post(
            "/_bulk",
            params={"refresh": "true" if refresh else "false"},
            content=ndjson.encode("utf-8"),
            headers={"Content-Type": "application/x-ndjson"},
        )
        resp.raise_for_status()
        return len(records)

    async def upsert_knowledge_document(
        self,
        doc_id: str,
        title: str,
        category: str,
        content: str,
        visibility: str = "internal",
        chunk_size: int = 420,
        chunk_overlap: int = 70,
        refresh: bool = True,
    ) -> int:
        if not settings.ELASTICSEARCH_ENABLED:
            return 0
        from app.rag.milvus_service import chunk_text

        chunks = chunk_text(content, max_chars=chunk_size, overlap=chunk_overlap)
        now_iso = datetime.now(UTC).isoformat()
        try:
            async with self._client(timeout=8.0) as client:
                await self._ensure_single_index(client, self.knowledge_index, KNOWLEDGE_INDEX_BODY)
                await client.post(
                    f"/{self.knowledge_index}/_delete_by_query",
                    params={"conflicts": "proceed", "refresh": "true" if refresh else "false"},
                    json={"query": {"term": {"doc_id": str(doc_id)}}},
                )
                records = [
                    (
                        f"{doc_id}_{idx}",
                        {
                            "doc_id": str(doc_id),
                            "doc_title": title,
                            "category": category,
                            "visibility": visibility,
                            "chunk_index": idx,
                            "content": piece,
                            "updated_at": now_iso,
                        },
                    )
                    for idx, piece in enumerate(chunks)
                ]
                return await self._bulk_upsert(client, self.knowledge_index, records, refresh=refresh)
        except Exception as exc:
            logger.warning("Elasticsearch upsert_knowledge_document failed for %s: %s", doc_id, exc)
            return 0

    async def delete_knowledge_document(self, doc_id: str) -> bool:
        if not settings.ELASTICSEARCH_ENABLED:
            return False
        try:
            async with self._client(timeout=5.0) as client:
                resp = await client.post(
                    f"/{self.knowledge_index}/_delete_by_query",
                    params={"conflicts": "proceed", "refresh": "true"},
                    json={"query": {"term": {"doc_id": str(doc_id)}}},
                )
                return resp.status_code in (200, 404)
        except Exception as exc:
            logger.warning("Elasticsearch delete_knowledge_document failed for %s: %s", doc_id, exc)
            return False

    async def search_knowledge_chunks(
        self,
        query: str,
        top_k: int = 12,
        visibility_filter: str | None = None,
        category_filter: str | None = None,
    ) -> dict[str, Any]:
        if not settings.ELASTICSEARCH_ENABLED or not (query or "").strip():
            return {"online": False, "took_ms": 0, "hits": [], "category_buckets": []}

        filters: list[dict[str, Any]] = []
        if visibility_filter:
            filters.append({"term": {"visibility": visibility_filter}})
        if category_filter and category_filter != "all":
            filters.append({"term": {"category": category_filter}})

        dsl: dict[str, Any] = {
            "size": max(1, min(50, int(top_k))),
            "query": {
                "bool": {
                    "should": [
                        {
                            "multi_match": {
                                "query": query,
                                "fields": ["doc_title^3", "doc_title.std^2.5", "content", "content.std^1.2"],
                                "type": "best_fields",
                            }
                        },
                        {
                            "match_phrase": {
                                "doc_title": {
                                    "query": query,
                                    "slop": 1,
                                    "boost": 4.0,
                                }
                            }
                        },
                        {
                            "match_phrase": {
                                "content": {
                                    "query": query,
                                    "slop": 2,
                                    "boost": 2.0,
                                }
                            }
                        },
                    ],
                    "minimum_should_match": 1,
                    **({"filter": filters} if filters else {}),
                }
            },
            "highlight": {
                "pre_tags": ["<mark>"],
                "post_tags": ["</mark>"],
                "fields": {
                    "content": {"fragment_size": 160, "number_of_fragments": 2},
                    "content.std": {"fragment_size": 160, "number_of_fragments": 1},
                    "doc_title": {"number_of_fragments": 0},
                },
            },
            "aggs": {
                "categories": {
                    "terms": {"field": "category", "size": 20},
                }
            },
        }

        try:
            t0 = time.perf_counter()
            async with self._client(timeout=4.0) as client:
                resp = await client.post(f"/{self.knowledge_index}/_search", json=dsl)
                if resp.status_code == 404:
                    await self._ensure_single_index(client, self.knowledge_index, KNOWLEDGE_INDEX_BODY)
                    return {"online": True, "took_ms": 0, "hits": [], "category_buckets": []}
                resp.raise_for_status()
                body = resp.json()

            took_ms = int(body.get("took") or round((time.perf_counter() - t0) * 1000))
            raw_hits = body.get("hits", {}).get("hits", [])
            hits: list[dict[str, Any]] = []
            for rank_idx, item in enumerate(raw_hits, start=1):
                src = item.get("_source") or {}
                hl = _collect_highlights(item.get("highlight"), ("doc_title", "content", "content.std"))
                hits.append(
                    {
                        "es_id": item.get("_id"),
                        "doc_id": str(src.get("doc_id", "")),
                        "doc_title": str(src.get("doc_title", "")),
                        "category": str(src.get("category", "")),
                        "visibility": str(src.get("visibility", "internal")),
                        "chunk_index": int(src.get("chunk_index", 0) or 0),
                        "content": str(src.get("content", "")),
                        "es_rank": rank_idx,
                        "es_score": round(float(item.get("_score") or 0.0), 4),
                        "highlights": hl,
                    }
                )

            buckets = [
                {"category": str(b.get("key", "")), "count": int(b.get("doc_count", 0))}
                for b in body.get("aggregations", {}).get("categories", {}).get("buckets", [])
                if b.get("key")
            ]
            return {
                "online": True,
                "took_ms": took_ms,
                "hits": hits,
                "category_buckets": buckets,
            }
        except Exception as exc:
            logger.warning("Elasticsearch search_knowledge_chunks degraded to offline: %s", exc)
            return {"online": False, "took_ms": 0, "hits": [], "category_buckets": []}

    async def index_chat_message(
        self,
        *,
        message_id: uuid.UUID | str,
        session_id: uuid.UUID | str,
        tenant_id: uuid.UUID | str,
        session_title: str,
        sender_type: str,
        sender_name: str,
        content: str,
        status: str = "completed",
        created_at: datetime | str | None = None,
        refresh: bool = True,
    ) -> bool:
        if not settings.ELASTICSEARCH_ENABLED or not (content or "").strip():
            return False
        ts_iso = created_at.isoformat() if isinstance(created_at, datetime) else (created_at or datetime.now(UTC).isoformat())
        try:
            async with self._client(timeout=4.0) as client:
                await self._ensure_single_index(client, self.chat_index, CHAT_INDEX_BODY)
                resp = await client.put(
                    f"/{self.chat_index}/_doc/{message_id}",
                    params={"refresh": "true" if refresh else "false"},
                    json={
                        "message_id": str(message_id),
                        "session_id": str(session_id),
                        "tenant_id": str(tenant_id),
                        "session_title": session_title,
                        "sender_type": sender_type,
                        "sender_name": sender_name,
                        "status": status,
                        "content": content,
                        "created_at": ts_iso,
                    },
                )
                return resp.status_code in (200, 201)
        except Exception as exc:
            logger.debug("Elasticsearch index_chat_message skipped (%s): %s", message_id, exc)
            return False

    async def delete_chat_messages_by_ids(self, message_ids: list[str], *, refresh: bool = True) -> bool:
        if not settings.ELASTICSEARCH_ENABLED or not message_ids:
            return False
        try:
            lines = [
                json.dumps({"delete": {"_index": self.chat_index, "_id": str(mid)}}, ensure_ascii=False)
                for mid in message_ids
            ]
            ndjson = "\n".join(lines) + "\n"
            async with self._client(timeout=4.0) as client:
                resp = await client.post(
                    "/_bulk",
                    params={"refresh": "true" if refresh else "false"},
                    content=ndjson.encode("utf-8"),
                    headers={"Content-Type": "application/x-ndjson"},
                )
                return resp.status_code == 200
        except Exception as exc:
            logger.debug("Elasticsearch delete_chat_messages_by_ids skipped: %s", exc)
            return False

    async def delete_session_messages(self, session_id: str) -> bool:
        if not settings.ELASTICSEARCH_ENABLED:
            return False
        try:
            async with self._client(timeout=4.0) as client:
                resp = await client.post(
                    f"/{self.chat_index}/_delete_by_query",
                    params={"conflicts": "proceed", "refresh": "true"},
                    json={"query": {"term": {"session_id": str(session_id)}}},
                )
                return resp.status_code in (200, 404)
        except Exception as exc:
            logger.debug("Elasticsearch delete_session_messages skipped: %s", exc)
            return False

    async def search_chat_messages(
        self,
        query: str,
        *,
        tenant_id: uuid.UUID | str | None = None,
        is_internal: bool = False,
        limit: int = 30,
    ) -> dict[str, Any]:
        clean_q = (query or "").strip()
        if not settings.ELASTICSEARCH_ENABLED or not clean_q:
            return {"online": False, "took_ms": 0, "total": 0, "hits": [], "sender_buckets": []}

        # 非内部角色（advertiser）强制 fail-closed 按 tenant_id Term 过滤
        if not is_internal and not tenant_id:
            return {"online": True, "took_ms": 0, "total": 0, "hits": [], "sender_buckets": []}

        filters: list[dict[str, Any]] = []
        if not is_internal:
            filters.append({"term": {"tenant_id": str(tenant_id)}})

        dsl: dict[str, Any] = {
            "size": max(1, min(50, int(limit))),
            "query": {
                "bool": {
                    # 必须由消息正文（content / content.std）命中，避免仅因 session_title 命中召回无关系统提示或历史气泡
                    "must": [
                        {
                            "multi_match": {
                                "query": clean_q,
                                "fields": ["content", "content.std^1.2"],
                                "type": "best_fields",
                            }
                        }
                    ],
                    # 在正文命中的前提下，短语紧邻度与会话标题相关性作为排序加分
                    "should": [
                        {
                            "match_phrase": {
                                "content": {
                                    "query": clean_q,
                                    "slop": 2,
                                    "boost": 2.5,
                                }
                            }
                        },
                        {
                            "multi_match": {
                                "query": clean_q,
                                "fields": ["session_title^2", "session_title.std^1.8"],
                                "type": "best_fields",
                            }
                        },
                    ],
                    **({"filter": filters} if filters else {}),
                }
            },
            "highlight": {
                "pre_tags": ["<mark>"],
                "post_tags": ["</mark>"],
                "fields": {
                    "content": {"fragment_size": 140, "number_of_fragments": 2},
                    "content.std": {"fragment_size": 140, "number_of_fragments": 1},
                },
            },
            "aggs": {
                "by_sender": {
                    "terms": {"field": "sender_type", "size": 10},
                }
            },
        }

        try:
            async with self._client(timeout=4.0) as client:
                resp = await client.post(f"/{self.chat_index}/_search", json=dsl)
                if resp.status_code == 404:
                    await self._ensure_single_index(client, self.chat_index, CHAT_INDEX_BODY)
                    return {"online": True, "took_ms": 0, "total": 0, "hits": [], "sender_buckets": []}
                resp.raise_for_status()
                body = resp.json()

            took_ms = int(body.get("took") or 0)
            hits_block = body.get("hits") or {}
            raw_hits = hits_block.get("hits") or []
            total_val = hits_block.get("total", {})
            total = int(total_val.get("value", len(raw_hits)) if isinstance(total_val, dict) else len(raw_hits))

            results: list[dict[str, Any]] = []
            for item in raw_hits:
                src = item.get("_source") or {}
                hl = _collect_highlights(item.get("highlight"), ("content", "content.std"))
                snippet = hl[0] if hl else str(src.get("content", ""))[:160]
                results.append(
                    {
                        "message_id": str(src.get("message_id", item.get("_id", ""))),
                        "session_id": str(src.get("session_id", "")),
                        "tenant_id": str(src.get("tenant_id", "")),
                        "session_title": str(src.get("session_title", "")),
                        "sender_type": str(src.get("sender_type", "")),
                        "sender_name": str(src.get("sender_name", "")),
                        "status": str(src.get("status", "completed")),
                        "score": round(float(item.get("_score") or 0.0), 4),
                        "highlight": snippet,
                        "highlights": hl,
                        "content": str(src.get("content", "")),
                        "created_at": str(src.get("created_at", "")),
                    }
                )

            buckets = [
                {"sender_type": str(b.get("key", "")), "count": int(b.get("doc_count", 0))}
                for b in body.get("aggregations", {}).get("by_sender", {}).get("buckets", [])
                if b.get("key")
            ]
            return {
                "online": True,
                "took_ms": took_ms,
                "total": total,
                "hits": results,
                "sender_buckets": buckets,
            }
        except Exception as exc:
            logger.warning("Elasticsearch search_chat_messages degraded: %s", exc)
            return {"online": False, "took_ms": 0, "total": 0, "hits": [], "sender_buckets": []}

    async def bootstrap_and_backfill(self) -> dict[str, Any]:
        """应用启动时幂等创建双索引，并在索引为空时自动全量回填 PG 中的知识文档与聊天消息."""
        if not settings.ELASTICSEARCH_ENABLED:
            return {"enabled": False, "knowledge_indexed": 0, "chat_indexed": 0}
        from app.rag.milvus_service import chunk_text

        k_indexed = 0
        c_indexed = 0
        try:
            async with self._client(timeout=15.0) as client:
                await self._ensure_single_index(client, self.knowledge_index, KNOWLEDGE_INDEX_BODY)
                await self._ensure_single_index(client, self.chat_index, CHAT_INDEX_BODY)

                k_count = await self._count_index(client, self.knowledge_index)
                c_count = await self._count_index(client, self.chat_index)

                async with AsyncSessionLocal() as db:
                    if k_count == 0:
                        docs = (await db.execute(select(KnowledgeDocument))).scalars().all()
                        records: list[tuple[str, dict[str, Any]]] = []
                        for d in docs:
                            pieces = chunk_text(d.content or "", max_chars=d.chunk_size, overlap=d.chunk_overlap)
                            ts = d.updated_at.isoformat() if d.updated_at else datetime.now(UTC).isoformat()
                            for idx, piece in enumerate(pieces):
                                records.append(
                                    (
                                        f"{d.id}_{idx}",
                                        {
                                            "doc_id": str(d.id),
                                            "doc_title": d.title,
                                            "category": d.category,
                                            "visibility": d.visibility,
                                            "chunk_index": idx,
                                            "content": piece,
                                            "updated_at": ts,
                                        },
                                    )
                                )
                        k_indexed = await self._bulk_upsert(client, self.knowledge_index, records, refresh=True)

                    if c_count == 0:
                        rows = (
                            await db.execute(
                                select(ChatMessage, ChatSession.title)
                                .join(ChatSession, ChatSession.id == ChatMessage.session_id)
                            )
                        ).all()
                        chat_records: list[tuple[str, dict[str, Any]]] = []
                        for msg, sess_title in rows:
                            if not (msg.content or "").strip():
                                continue
                            chat_records.append(
                                (
                                    str(msg.id),
                                    {
                                        "message_id": str(msg.id),
                                        "session_id": str(msg.session_id),
                                        "tenant_id": str(msg.tenant_id),
                                        "session_title": sess_title or "",
                                        "sender_type": msg.sender_type,
                                        "sender_name": msg.sender_name,
                                        "status": getattr(msg, "status", "completed"),
                                        "content": msg.content,
                                        "created_at": msg.created_at.isoformat()
                                        if msg.created_at
                                        else datetime.now(UTC).isoformat(),
                                    },
                                )
                            )
                        c_indexed = await self._bulk_upsert(client, self.chat_index, chat_records, refresh=True)

            logger.info(
                "Elasticsearch bootstrap ready (backfilled knowledge=%d, chat=%d).",
                k_indexed,
                c_indexed,
            )
            return {"enabled": True, "knowledge_indexed": k_indexed, "chat_indexed": c_indexed}
        except Exception as exc:
            logger.warning("Elasticsearch bootstrap_and_backfill deferred/offline: %s", exc)
            return {"enabled": True, "knowledge_indexed": 0, "chat_indexed": 0, "error": str(exc)}


es_service = ElasticsearchService()
