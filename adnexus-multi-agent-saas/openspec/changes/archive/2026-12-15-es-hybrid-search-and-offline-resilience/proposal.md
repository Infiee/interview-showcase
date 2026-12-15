# 变更提案：引入 Elasticsearch 8.17 异构混合 RAG、多租户聊天全文检索及聊天离线容错加固

## Why
1. **高价值面试技术栈协同（ES ⊕ Milvus ⊕ PG18）**：在已有 Milvus v3.0.5 向量库（内置基础 BM25）和 PostgreSQL 18（行级隔离）的架构基础上，现实企业检索系统通常将独立 **Elasticsearch 8.17** 用于多字段加权（`doc_title^3`）、短语提权（`match_phrase`）、服务端 `<mark>` 高亮摘要、聚合分面统计（`terms` aggregations）以及跨会话非结构化聊天消息全文检索。将 ES 精准嵌入知识库 RAG 消融对比与多租户聊天记录搜索，可消除“为加 ES 而加 ES”的冗余感，凸显三引擎互补架构选型深度。
2. **聊天发包前极端离线边界保护**：此前断线续流已覆盖“发出请求拿到 `run_id` 之后”的断线场景；但在浏览器完全离线或首包 `POST /messages/stream` 未到达后端即失败时，原逻辑先清空了 `inputText` 且缺乏浏览器 `online / offline` 自动感知重挂接。

## What Changes
- **Elasticsearch 8.17 基础设施与异步客户端**：在 `docker-compose.yml` 新增轻量单节点 `adnexus-elasticsearch`（`512m` JVM，`cjk` + `standard` 多子字段分词免插件），并在 [es_service.py](backend/app/rag/es_service.py) 基于 `httpx.AsyncClient` 实现幂等建索引、启动自动全量回填、双写同步、多租户隔离与异常降级。
- **跨引擎异构混合 RAG 与 6 路消融实验台**：在 [milvus_service.py](backend/app/rag/milvus_service.py) 与 [knowledge.py](backend/app/api/v1/knowledge.py) 扩展 `es_bm25` 与 `es_milvus_hybrid_rerank`（ES 倒排 ⊕ Milvus Dense → 应用层 RRF → `bge-reranker-v2-m3` 精排），将实验台消融升级为 6 路 3×2 对比矩阵并展示 ES 服务端 `<mark>` 高亮及分类聚合标签；ES 离线时无缝回退至 Milvus 内置检索。
- **多租户聊天记录全文检索**：所有 `ChatMessage` 落库同步写入 `adnexus_chat_messages`（`advertiser` 严格按 `tenant_id` Term Filter 隔离），暴露 `GET /api/v1/chat/messages/search` 并在 `/chat-desk` 左栏提供防抖高亮搜索与直达跳转（ES 离线回退 PG18 RLS `ILIKE`）。
- **聊天离线前端体验加固**：在 [chat-desk/index.tsx](frontend/src/features/chat-desk/index.tsx) 实现首包发送未获 `run_id` 失败时回填草稿文本、离线发送拦截及 `window` `online / offline` 自动提示与断点重挂接。

## Capabilities

### New Capabilities
- （无；复用并增强现有活体规格）

### Modified Capabilities
- `hybrid-rag-knowledge`: 新增 Elasticsearch 8.17 独立倒排检索 `es_bm25` 与 ES + Milvus 跨引擎 RRF + Rerank 异构检索能力、6 路消融对比与知识库双写同步。
- `chat-stream-durability`: 新增基于 Elasticsearch 的多租户聊天消息全文高亮搜索与前端发包前离线草稿保护 / `online-offline` 自动恢复能力。

## Impact
- **基础编排与配置**：[docker-compose.yml](docker-compose.yml)、[config.py](backend/app/core/config.py)
- **后端核心模块**：[es_service.py](backend/app/rag/es_service.py)、[main.py](backend/app/main.py)、[milvus_service.py](backend/app/rag/milvus_service.py)、[knowledge.py](backend/app/api/v1/knowledge.py)、[chat.py](backend/app/api/v1/chat.py)、[sales_graph.py](backend/app/agents/sales_graph.py)、[stream_manager.py](backend/app/agents/stream_manager.py)
- **前端工作台**：[types.ts](frontend/src/features/knowledge-rag/types.ts)、[knowledge-rag/index.tsx](frontend/src/features/knowledge-rag/index.tsx)、[chat-desk/index.tsx](frontend/src/features/chat-desk/index.tsx)
- **多租户与商业底价红线**：ES 知识库检索延续 `visibility="public"` 隔离；ES 聊天检索对 `advertiser` 强制注入 `tenant_id` Term Filter，严禁越权跨租户命中。
- **Non-Goals**：不替换 PostgreSQL 事务存储与 Milvus HNSW 向量主库；不构建需离线下载第三方 zip 的自定义 IK 分词镜像。
