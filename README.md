# Interview Engineering Showcase

面向全栈工程师 / AI Multi-Agent 工程师 / LLMOps 方向的代表性实战项目合集（Monorepo 结构，持续扩展）。

---

## 项目目录索引（Projects）

| 目录 | 项目名称 | 核心技术栈 | 核心工程亮点 |
| :--- | :--- | :--- | :--- |
| [adnexus-multi-agent-saas](./adnexus-multi-agent-saas) | **AdNexus 智联商务通**<br/>广告联盟多 Agent 与 LLMOps SaaS 平台 | React 19 · Vite · Shadcn Admin · FastAPI · LangGraph 1.x · Milvus v3.0.5 · PostgreSQL 18 (RLS + Checkpointer) · Redis 8 · Celery · Langfuse v4 · ClickHouse 26.3 | 原生 HITL 破底价审批（`interrupt()` / `Command(resume=...)`）、双向安全护栏、Milvus `bge-m3` + 中文 `BM25` + `bge-reranker-v2-m3` 四路消融 RAG、Langfuse v4 全链路追踪、12 条 Golden Dataset 自动评测、标准 `/mcp` JSON-RPC 2.0 服务端 |

---

## 快速查阅

- 进入单个项目目录查看完整架构图、ADR 权衡说明与 Docker Compose 启动方式：[`./adnexus-multi-agent-saas/README.md`](./adnexus-multi-agent-saas/README.md)
- 后续新增其它面试展示项目时，直接在本仓库根目录新增独立子目录并更新上方索引表即可。
