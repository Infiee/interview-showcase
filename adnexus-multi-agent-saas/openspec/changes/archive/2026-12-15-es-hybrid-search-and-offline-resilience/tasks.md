## 1. OpenSpec 变更立项
- [x] 1.1 初始化 `es-hybrid-search-and-offline-resilience` 变更并完成 `proposal.md`、`design.md` 与 `hybrid-rag-knowledge` / `chat-stream-durability` Delta Specs 严格校验

## 2. Elasticsearch 8.17 容器基础设施与配置
- [x] 2.1 在 `docker-compose.yml` 新增轻量单节点 `adnexus-elasticsearch`（8.17.3, 512m JVM, `disk.threshold_enabled=false`, 命名卷 `adnexus_es_data`）并向后端与 Celery 注入 `ELASTICSEARCH_URL`
- [x] 2.2 在 `backend/app/core/config.py` 新增 Elasticsearch URL、开关与双索引名称配置

## 3. ElasticsearchService 引擎与跨引擎 RAG / 多租户聊天检索 API
- [x] 3.1 新建 `backend/app/rag/es_service.py`，实现双索引 `cjk + standard` Mapping、`bootstrap_and_backfill()` 全量回填、多字段+短语提权+高亮+分类聚合检索及多租户聊天搜索
- [x] 3.2 在 `backend/app/main.py` 挂载启动自动回填与 `/api/v1/health` 集群健康探针
- [x] 3.3 升级 `backend/app/rag/milvus_service.py` 与 `backend/app/api/v1/knowledge.py`，实现 `es_bm25`、`es_milvus_hybrid_rerank`（应用层 RRF + Rerank）、6 路消融对比与知识库双写同步
- [x] 3.4 在 `sales_graph.py`、`stream_manager.py`、`chat.py` 实现 `ChatMessage` 实时 ES 同步（含重新生成前清理失效消息），并新增 `GET /api/v1/chat/messages/search`

## 4. 前端工作台升级与断网离线体验加固
- [x] 4.1 更新 `frontend/src/features/knowledge-rag/`：支持 ES 在线状态与切片计数展示、`es_bm25` / `es_milvus_hybrid_rerank` 切换、XSS 安全 `<mark>` 高亮、分类聚合过滤标签与 6 路 3×2 消融矩阵
- [x] 4.2 更新 `frontend/src/features/chat-desk/index.tsx`：左侧边栏新增 ES 跨会话高亮全文搜索跳转，并补齐离线横幅、首包失败草稿恢复及 `online` 自动重挂接

## 5. 全链路验证、OpenSpec 归档与文档沉淀
- [x] 5.1 在 `backend/tests/test_core_flows.py` 新增知识库 ES 双写/6 路检索/权限隔离与聊天消息 ES 搜索/租户隔离 2 项集成测试，全量 `pytest -v` 达到 `16 passed`
- [x] 5.2 前端执行 `pnpm lint && pnpm build` 通过（0 errors, 0 warnings），重建启动包含 ES 在内的全量容器并确认健康无异常
- [x] 5.3 使用真实浏览器完成 `/knowledge-rag` 跨引擎检索与 6 路消融、`/chat-desk` 跨会话 ES 高亮搜索端到端验收
- [x] 5.4 完成 OpenSpec 归档（`openspec archive es-hybrid-search-and-offline-resilience --yes` & `openspec validate --all --strict`）并更新 `README.md` 架构图与面试问答
