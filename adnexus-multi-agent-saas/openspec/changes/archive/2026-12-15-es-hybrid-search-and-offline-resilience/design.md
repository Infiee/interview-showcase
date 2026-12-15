# 架构设计：Elasticsearch 8.17 异构混合 RAG、多租户聊天搜索与离线加固

## Context
AdNexus 本地 OrbStack 环境当前 12 个容器共占约 `3.31 GiB` / `7.82 GiB` 内存，尚有充裕资源容纳轻量级 ES 实例，但需要规避单节点磁盘水位只读锁、测试事件循环绑定冲突以及第三方插件离线安装风险。

## Goals / Non-Goals
- **Goals**:
  1. 在约 `650~960 MiB` 内存预算内稳定运行官方 `elasticsearch:8.17.3` 单节点集群并保持 `green/yellow` 健康状态。
  2. 为 `/knowledge-rag` 增加可量化的 `es_bm25` 与 `es_milvus_hybrid_rerank`（ES 倒排 ⊕ Milvus Dense HNSW → RRF `k=60` → BGE Rerank）6 路对比，凸显 `doc_title^3`、`match_phrase` 提权、`<mark>` 服务端高亮与 `terms` 聚合差异。
  3. 为 `/chat-desk` 提供按租户严格隔离的跨会话历史消息全文检索（毫秒级高亮与会话直达），并在服务端与浏览器断网边界实现无感降级与草稿保护。
- **Non-Goals**:
  - 不在 ES 中持久化向量（避免与 Milvus HNSW 重复占用双份 1024 维索引内存）。

## Decisions
1. **基于 `httpx.AsyncClient` 直连 ES 8.17 HTTP REST API**
   - 直接复用项目既有 `httpx` 异步客户端而非额外引入重型官方 SDK 连接池，天然匹配 FastAPI 与 `pytest-asyncio` 函数级循环，无事件循环残留闭合异常。
2. **官方 `elasticsearch:8.17.3` + `cjk` / `standard` 多子字段映射 + 命名卷持久化**
   - 内置 `cjk` 二元分词叠加 `.std`（`standard`）精确子字段，无需外网编译安装 IK 插件即可精准召回广告联盟中英数字混排术语（如 `短剧CPS`、`S2S Postback`、`75%`、`T+3`）。
   - 单节点配置 `number_of_shards: 1`、`number_of_replicas: 0`（单节点即达 `green`），并关闭 `cluster.routing.allocation.disk.threshold_enabled=false` 防止宿主机磁盘高占用导致索引只读。
3. **应用层 `(doc_id, chunk_index)` 跨引擎 RRF 融合 + 自动优雅降级**
   - 并行执行 Milvus `dense_vector`（`asyncio.to_thread`）与 ES `search_knowledge_chunks`，在 Python 层以 `1 / (60 + rank)` 融合 `rrf_score` 后送入 `bge-reranker-v2-m3`。
   - 当 ES 容器不可达或超时时，检索自动回退至 Milvus 内置 `bm25_only` / `hybrid_rerank`，聊天搜索自动回退至受 PG18 RLS 保护的 `ILIKE` 查询。
4. **前端 XSS 安全的 `<mark>` 解析器**
   - 新增纯 React 分词函数 `parseMarkSegments`，仅切分 ES 返回的 `<mark>...</mark>` 片段为 React 元素，不使用 `dangerouslySetInnerHTML`。

## Risks / Trade-offs
- **双写一致性**：知识库与聊天消息主库仍在 PostgreSQL，同步写入 ES 若遇到 ES 瞬时宕机不会阻塞主事务；可通过 `POST /api/v1/knowledge/rebuild-index` 或重启自动回填全量修复索引。
