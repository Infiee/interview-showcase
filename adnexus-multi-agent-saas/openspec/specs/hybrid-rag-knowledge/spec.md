# hybrid-rag-knowledge Specification

## Purpose
定义 AdNexus 工业级混合 RAG 知识库引擎（`milvus_service.py`、`knowledge.py`）的核心行为契约：基于 Milvus v3.0.5 实现 Dense 向量 + 中文 BM25 稀疏双路召回与 RRF 融合精排，提供四模式消融实验透视，并强制执行内部文档与公开文档的角色可见性隔离。

## Requirements

### Requirement: Two-Stage Hybrid Retrieval with RRF and Cross-Encoder Rerank
知识库检索系统 MUST 支持基于 Milvus v3.0.5 的双路混合召回与精排管道：并行执行 `BAAI/bge-m3` 1024 维稠密向量检索与中文分词 `BM25` 检索，通过 `RRFRanker` 粗排融合后送入 `bge-reranker-v2-m3` 交叉编码精排，并在外部 Embedding/Reranker 不可用时无缝降级至本地确定性词法兜底以保障服务可用性。

#### Scenario: Hybrid retrieve and rerank returns cited knowledge chunks with stage scores
- **WHEN** 业务请求或 `search_alliance_knowledge` 工具查询联盟政策、渠道矩阵或 S2S Postback 归因规范
- **THEN** `milvus_rag.hybrid_retrieve_and_rerank` MUST 返回按相关性排序的切片列表，并包含每条命中切片的 `doc_title`、`category`、`visibility`、`rrf_score` 与 `rerank_score`（或精排得分字段）

### Requirement: Four-Mode Retrieval Ablation Workbench
系统 MUST 在知识库实验台提供四模式并排消融能力，以便工程团队定量评估 Dense、BM25、RRF 融合与精排的召回质量及名次变化。

#### Scenario: Ablation endpoint compares dense_only, bm25_only, hybrid_rrf and hybrid_rerank
- **WHEN** 内部用户调用四模式混合检索消融接口输入检索词
- **THEN** 系统 MUST 返回 `dense_only`、`bm25_only`、`hybrid_rrf` 与 `hybrid_rerank` 四路检索结果、分阶段耗时拆解以及精排名次跃迁（`rank_delta`）

### Requirement: Role-Based Knowledge Visibility Isolation
知识库系统 MUST 强制隔离 `internal`（内部保密策略/话术）与 `public`（可对外公开政策）两类知识文档；外部广告主角色 MUST NOT 检索、列出或通过聊天引用访问任何 `visibility="internal"` 的文档与切片。

#### Scenario: Advertiser queries filter out internal knowledge documents and chunks
- **WHEN** `advertiser` 角色（如广告主代表）访问知识库文档列表、发起 RAG 检索或在对话中触发知识库引用
- **THEN** 后端 MUST 强制施加 `visibility == "public"` 过滤条件，响应结果中 MUST NOT 包含任何 `internal` 文档或切片，且广告主越权增删改文档 MUST 返回 HTTP `403`

### Requirement: Cross-Engine Heterogeneous Hybrid Retrieval with Elasticsearch and Milvus
知识库引擎 MUST 在保留 Milvus 能力的基础上接入独立 Elasticsearch 8.17 倒排索引（`adnexus_knowledge_chunks`），提供 `es_bm25`（含 `doc_title^3` 提权、`match_phrase` 短语提权、服务端 `<mark>` 高亮摘要及 `category` 聚合统计）与 `es_milvus_hybrid_rerank`（ES 倒排召回 ⊕ Milvus Dense HNSW → 应用层 RRF 融合 → `bge-reranker-v2-m3` 精排）检索模式，支持 6 路并发消融与知识文档双写同步，并在 ES 不可用时 MUST 自动降级至 Milvus 内置检索引擎且严守公开/内部可见性隔离。

#### Scenario: Heterogeneous ES+Milvus hybrid search and 6-way ablation preserve visibility isolation
- **WHEN** 用户在知识库工作台或接口调用 `es_bm25`、`es_milvus_hybrid_rerank` 或 `POST /api/v1/knowledge/compare`
- **THEN** 系统 MUST 返回包含 `es_rank`、`es_score`、`highlights`（`<mark>` 片段）及 `category_buckets` 聚合统计的检索结果，并在 `compare` 中并发输出包含上述 2 种模式在内的完整 6 路策略对比结果
- **AND** 若操作角色为 `advertiser`，系统 MUST 强制注入 `visibility == "public"` 过滤，绝不返回任何 `internal` 文档切片；当文档新增、编辑、删除、单篇同步或全库重建时 MUST 同步更新 ES 索引

#### Scenario: Graceful fallback when Elasticsearch service is unavailable
- **WHEN** `elasticsearch` 服务短暂离线或请求超时且用户发起 `es_bm25` 或 `es_milvus_hybrid_rerank` 检索
- **THEN** 系统 MUST NOT 抛出 HTTP `500`，而是自动降级执行 Milvus 内置 `bm25_only` 或 `hybrid_rerank` 并标记 `es_online = false` 与 `es_fallback = true`
