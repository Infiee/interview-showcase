# Interview Engineering Showcase

面向全栈工程师 / AI Multi-Agent 工程师 / LLMOps 方向的代表性实战项目合集（Monorepo 结构，持续扩展）。

---

## 项目目录索引（Projects）

| 目录 | 项目名称 | 核心技术栈 | 核心工程亮点 |
| :--- | :--- | :--- | :--- |
| [adnexus-multi-agent-saas](./adnexus-multi-agent-saas) | **AdNexus 智联商务通**<br/>广告联盟多 Agent 与 LLMOps SaaS 平台 | React 19 · Vite · Shadcn Admin · FastAPI · LangGraph 1.x · Milvus v3.0.5 · PostgreSQL 18 (RLS + Checkpointer) · Redis 8 · Celery · Langfuse v4 · ClickHouse 26.3 | 原生 HITL 破底价审批（`interrupt()` / `Command(resume=...)`）、双向安全护栏、Milvus `bge-m3` + 中文 `BM25` + `bge-reranker-v2-m3` 四路消融 RAG、Langfuse v4 全链路追踪、12 条 Golden Dataset 自动评测、标准 `/mcp` JSON-RPC 2.0 服务端 |

---

## 代表项目运行实景预览（AdNexus 智联商务通）

> 无需启动本地容器即可直观查看系统效果；完整 5 张高分屏截图与 10 道面试深挖 Q&A 请查看 [项目详情文档](./adnexus-multi-agent-saas/README.md)。

| 运营总览看板 | 商务谈判 HITL 破底价特批 |
| :---: | :---: |
| ![运营总览看板](./adnexus-multi-agent-saas/docs/screenshots/01-dashboard-overview.png) | ![智能商务工作台 HITL](./adnexus-multi-agent-saas/docs/screenshots/02-chat-desk-hitl.png) |

| 独立混合 RAG 实验台（BGE + BM25 + Rerank） | 多 Agent 调度与 LLMOps 可观测中心 |
| :---: | :---: |
| ![知识库与混合 RAG](./adnexus-multi-agent-saas/docs/screenshots/03-knowledge-hybrid-rag.png) | ![多 Agent LLMOps 中枢](./adnexus-multi-agent-saas/docs/screenshots/04-orchestrator-llmops.png) |

---

## 快速查阅

- 进入单个项目目录查看完整架构图、ADR 权衡说明与 Docker Compose 启动方式：[`./adnexus-multi-agent-saas/README.md`](./adnexus-multi-agent-saas/README.md)
- 后续新增其它面试展示项目时，直接在本仓库根目录新增独立子目录并更新上方索引表即可。
