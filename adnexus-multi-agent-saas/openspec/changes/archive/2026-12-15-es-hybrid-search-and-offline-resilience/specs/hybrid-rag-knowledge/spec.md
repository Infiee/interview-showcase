## ADDED Requirements

### Requirement: Cross-Engine Heterogeneous Hybrid Retrieval with Elasticsearch and Milvus
知识库引擎 MUST 在保留 Milvus 能力的基础上接入独立 Elasticsearch 8.17 倒排索引（`adnexus_knowledge_chunks`），提供 `es_bm25`（含 `doc_title^3` 提权、`match_phrase` 短语提权、服务端 `<mark>` 高亮摘要及 `category` 聚合统计）与 `es_milvus_hybrid_rerank`（ES 倒排召回 ⊕ Milvus Dense HNSW → 应用层 RRF 融合 → `bge-reranker-v2-m3` 精排）检索模式，支持 6 路并发消融与知识文档双写同步，并在 ES 不可用时 MUST 自动降级至 Milvus 内置检索引擎且严守公开/内部可见性隔离。

#### Scenario: Heterogeneous ES+Milvus hybrid search and 6-way ablation preserve visibility isolation
- **WHEN** 用户在知识库工作台或接口调用 `es_bm25`、`es_milvus_hybrid_rerank` 或 `POST /api/v1/knowledge/compare`
- **THEN** 系统 MUST 返回包含 `es_rank`、`es_score`、`highlights`（`<mark>` 片段）及 `category_buckets` 聚合统计的检索结果，并在 `compare` 中并发输出包含上述 2 种模式在内的完整 6 路策略对比结果
- **AND** 若操作角色为 `advertiser`，系统 MUST 强制注入 `visibility == "public"` 过滤，绝不返回任何 `internal` 文档切片；当文档新增、编辑、删除、单篇同步或全库重建时 MUST 同步更新 ES 索引

#### Scenario: Graceful fallback when Elasticsearch service is unavailable
- **WHEN** `elasticsearch` 服务短暂离线或请求超时且用户发起 `es_bm25` 或 `es_milvus_hybrid_rerank` 检索
- **THEN** 系统 MUST NOT 抛出 HTTP `500`，而是自动降级执行 Milvus 内置 `bm25_only` 或 `hybrid_rerank` 并标记 `es_online = false` 与 `es_fallback = true`
