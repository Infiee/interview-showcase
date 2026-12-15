# AdNexus 智联商务通 —— 面向广告联盟的企业级多 Agent 与 LLMOps SaaS 平台

**AdNexus** 是一套针对**广告联盟 / 流量渠道商业化闭环**打造的生产级多 Agent 全栈 SaaS 系统。项目并非单轮 Prompt 演示玩具，而是围绕真实商业化痛点完整构建了：
- **LangGraph 1.x 状态机与原生 HITL 中断/恢复**（`AsyncPostgresSaver` 持久化检查点 + 破底价 `interrupt()` 冻结 + 主管 `Command(resume=...)` 无缝恢复）
- **确定性刊例算价与双向安全护栏**（配对边界安全的上下文窗口摘要裁剪 + 防 Prompt Injection / 防套底价输入输出护栏）
- **两阶段工业级与跨引擎异构混合 RAG 工作台**（`Milvus 3.0.5` `BAAI/bge-m3` 1024 维向量 + `Elasticsearch 8.17` 多字段提权倒排 `Title^3` + 中文 `BM25` → 跨引擎 RRF → `bge-reranker-v2-m3` 精排，支持 6 路消融对比、多租户聊天全文检索与角色可见性隔离）
- **自部署 Langfuse v4 + ClickHouse 26.3 全链路可观测中心**（OpenTelemetry 全链路追踪、站内甘特瀑布流抽屉、故障演练沙盒、DeepSeek 官方 `/user/balance` 实时余额监控与精确 `Cache Hit` Token 统计）
- **Golden Dataset 自动化回归评测 + 标准 MCP (Model Context Protocol) 协议服务**（12 条基准用例自动写入 Langfuse v4 Score；标准 `/mcp` JSON-RPC 2.0 端点）
- **PostgreSQL 18 原生 `uuidv7()` + 内核级 RLS（Row-Level Security）多租户隔离**与 Celery 异步盯盘联动 CRM
- **OpenSpec 规范驱动开发（SDD）工程治理闭环**（[openspec/config.yaml](openspec/config.yaml) + 6 项核心能力 Living Specs + 归档变更留痕，与 Golden Eval 协同防止需求漂移与版本回归）。

---

## 一、 核心架构全景（System Architecture）

```mermaid
flowchart TB
    User["浏览器管理台 / 外部 MCP Client"] -->|":3000 (SPA + /api + /mcp)"| Nginx["Nginx 反向代理 (:3000)"]
    Nginx -->|"/api/* SSE & REST"| API["FastAPI 异步网关 (:8000)"]
    Nginx -->|"/mcp JSON-RPC 2.0"| MCP["MCP Server (/mcp)"]

    subgraph Orchestration["LangGraph 1.x 双工作流与安全底座"]
        Guard["双向安全护栏 & 配对安全窗口裁剪<br/>(guardrails.py)"]
        Sales["商务谈判状态机 (sales_graph.py)<br/>Dispatch → SalesAgent ⇄ Tools → CRM Handoff"]
        HITL["确定性刊例校验 & interrupt()<br/>(tools.py + checkpointer.py)"]
        Monitor["小时级异步盯盘 (monitor_graph.py)<br/>Rule Scan → Brief LLM → Risk CRM"]
        LLM["主备容灾大模型网关 (llm_gateway.py)<br/>DeepSeek → Qwen-Plus Failover + /user/balance"]
    end

    API --> Guard --> Sales --> HITL
    API --> MCP
    Sales --> LLM
    Monitor --> LLM

    subgraph Storage["数据与检索存储层"]
        PG["PostgreSQL 18<br/>(uuidv7 + RLS 行级隔离 + LangGraph Checkpointer)"]
        Milvus["Milvus v3.0.5 + MinIO + etcd<br/>(bge-m3 Dense + 中文 BM25 + bge-reranker)"]
        ES["Elasticsearch 8.17.3<br/>(cjk+standard 倒排 Title^3 + 聊天全文高亮)"]
        Redis["Redis 8<br/>(Redis Streams 断点续流 / PubSub / Celery)"]
    end

    subgraph Observability["LLMOps 可观测与评测闭环"]
        OTel["Langfuse v4 + Worker + ClickHouse 26.3 (:3001)<br/>OTel Traces + Golden Eval Scores"]
        Eval["Golden Benchmark 12-Case Suite<br/>(RAG Hit@3 / Slot / HITL / Guardrail)"]
    end

    API --> PG
    API --> ES
    Sales --> Milvus
    Sales --> ES
    API --> Redis
    Celery["Celery Worker & Beat"] --> Redis
    Celery --> Monitor
    API --> OTel
    Eval --> OTel
```

### 运行效果实景截图（Live Local Demo）

> 以下均为本机 Docker Compose 全栈启动后（PostgreSQL 18 + Milvus 3.0.5 + Redis 8 + Langfuse v4 + DeepSeek + SiliconFlow `bge-m3`）的真实渲染截图：

#### 1. 运营总览看板 & 商务谈判 HITL 破底价人工特批
| 运营总览看板（14 天投放消耗 / 净毛利趋势与风控告警流） | 智能商务工作台（LangGraph `interrupt()` 冻结状态机与主管特批） |
| :---: | :---: |
| ![运营总览看板](./docs/screenshots/01-dashboard-overview.png) | ![智能商务工作台 HITL 特批](./docs/screenshots/02-chat-desk-hitl.png) |

#### 2. 独立混合 RAG 实验台 & 多 Agent LLMOps 可观测中枢
| 混合 RAG 中心（三阶段耗时瀑布 + `[1][2]` 角标溯源 + 白盒打分） | 多 Agent 调度中枢（实时余额 / Token 拆解 / 协作拓扑 / 故障演练） |
| :---: | :---: |
| ![知识库与混合 RAG 中心](./docs/screenshots/03-knowledge-hybrid-rag.png) | ![多 Agent 调度与可观测中心](./docs/screenshots/04-orchestrator-llmops.png) |

#### 3. 投放报表、异常流量注入与结算核减对账
![投放报表与结算核对](./docs/screenshots/05-reports-risk-monitor.png)

### 演示视频（Demo Videos）

> 以下为 `1280×720` 实机操作录屏（`.webm`），点击即可在 GitHub 在线播放或下载查看：

| 演示场景 | 说明 | 视频文件 |
| :--- | :--- | :--- |
| **1. 运营总览 & 商务谈判 HITL** | 展示总览看板跳转智能商务工作台、星辰短剧 75% 破底价 `interrupt()` 特批卡片与五维画像 | [01-hitl-chat-demo.webm](./docs/videos/01-hitl-chat-demo.webm) |
| **2. 混合 RAG 溯源 & 四路消融** | 展示 SSE 流式角标溯源问答、三阶段耗时瀑布及 Dense / BM25 / RRF / Rerank 四路消融对比 | [02-hybrid-rag-demo.webm](./docs/videos/02-hybrid-rag-demo.webm) |
| **3. LLMOps 调度中枢 & 结算对账** | 展示 DeepSeek 实时余额、Token 拆解、Multi-Agent 拓扑及投放报表与核减对账单 | [03-orchestrator-reports-demo.webm](./docs/videos/03-orchestrator-reports-demo.webm) |

---

## 二、 商务谈判 HITL 与护栏核心时序

```mermaid
sequenceDiagram
    actor Client as 甲方广告主 / 测试客户
    participant Disp as 调度中枢 + 安全护栏
    participant Sales as 商务对话 Agent
    participant Tool as 刊例算价 & Milvus RAG
    participant Dir as 内部商务总监 (HITL)
    participant CRM as 客户管理 Agent

    Client->>Disp: 发送诉求 / 压价 (如短剧 CPS 75% 分佣)
    Disp->>Disp: inspect_input_guardrail() 检测越狱/套底价
    alt 命中 Prompt Injection 或底价探测
        Disp-->>Client: 护栏安全拒答 + 写入 Guardrail Span & Langfuse
    else 安全放行
        Disp->>Sales: 意图分级 (S/A/B) + 提取结构化画像
        Sales->>Sales: trim_and_summarize_messages() 安全裁剪并压缩长期记忆
        Sales->>Tool: 调用 search_alliance_knowledge / calculate_campaign_quote
        alt 突破 70% 分佣红线或要求保底赔付
            Tool-->>Sales: 触发 LangGraph interrupt() 冻结状态机至 PG
            Sales-->>Dir: 工作台弹出【主管特批卡片】
            Dir->>Sales: 审批决定 via Command(resume={approved, approved_rate})
        end
        Sales->>Sales: sanitize_output_guardrail() 脱敏校验
        Sales-->>Client: SSE 流式输出专业报价回复 + 引用溯源
        Sales->>CRM: S/A 级高意向自动建档 + 派发跟进 SOP
    end
```

---

## 三、 核心模块与招聘能力矩阵

| 工程维度 | 实现方案与设计亮点 | 核心代码路径 |
| :--- | :--- | :--- |
| **状态机编排 & 原生 HITL** | `LangGraph 1.x StateGraph` + `AsyncPostgresSaver`，破底价时真正 `interrupt()` 挂起等待主管批复并 `Command(resume=...)` 无缝接续 | [sales_graph.py](backend/app/agents/sales_graph.py)<br>[tools.py](backend/app/agents/tools.py)<br>[checkpointer.py](backend/app/agents/checkpointer.py) |
| **流式断线重连 & 停/重控制** | `StreamRunManager` 后台任务解耦 + Redis Streams `after_id` 游标回放续流 + 会话级 `409` 互斥锁 + 显式 `/stop` 与 `/regenerate/stream`（配对安全修复悬空 `tool_calls`） | [stream_manager.py](backend/app/agents/stream_manager.py)<br>[chat.py](backend/app/api/v1/chat.py)<br>[index.tsx](frontend/src/features/chat-desk/index.tsx) |
| **上下文治理 & 双向护栏** | 原子化分组 `AIMessage(tool_calls)` + `ToolMessage` 防止 400 孤立报错；超限自动摘要写入 `long_term_memory`；输入防越狱/防套底价 + 输出脱敏 | [guardrails.py](backend/app/agents/guardrails.py) |
| **工业级混合 RAG 消融 & ES 全文检索** | `Milvus v3.0.5`（`bge-m3` + `BM25`）⊕ `Elasticsearch 8.17.3`（`doc_title^3` + `match_phrase` + `<mark>` 高亮 + 聚合分面）→ RRF → `bge-reranker-v2-m3` 6 路消融对比，及多租户历史聊天全文搜索 | [milvus_service.py](backend/app/rag/milvus_service.py)<br>[es_service.py](backend/app/rag/es_service.py)<br>[knowledge.py](backend/app/api/v1/knowledge.py) |
| **LLMOps & Langfuse v4** | 自部署 `Langfuse v4 (4.92.0)` + `ClickHouse 26.3 LTS`；站内甘特瀑布流抽屉、故障演练、精确 Token（`Cache Hit/Miss`）与 DeepSeek 官方实时余额 | [langfuse_tracing.py](backend/app/core/langfuse_tracing.py)<br>[orchestrator.py](backend/app/api/v1/orchestrator.py)<br>[llm_gateway.py](backend/app/core/llm_gateway.py) |
| **Golden Dataset 自动评测** | 12 条基准用例覆盖混合 RAG `Hit@3 / MRR`、槽位准确率、HITL 100% 拦截、越狱护栏，一键运行并向 Langfuse v4 写回 `NUMERIC` Score | [suite.py](backend/app/evals/suite.py)<br>[evals.py](backend/app/api/v1/evals.py) |
| **标准 MCP 协议服务端** | 基于 Streamable HTTP (JSON-RPC 2.0) 暴露 `/mcp` 与 `/api/v1/mcp/info`，支持 `initialize` / `tools/list` / `tools/call` 并集成可观测流水 | [server.py](backend/app/mcp/server.py) |
| **多租户 SaaS & 异步盯盘** | PostgreSQL 18 `uuidv7()` + `NOBYPASSRLS` 强制 RLS 行级隔离；Celery Worker/Beat 定时扫描空耗/CVR 暴跌并联动 CRM | [database.py](backend/app/core/database.py)<br>[monitor_graph.py](backend/app/agents/monitor_graph.py) |
| **OpenSpec 规范驱动研发 (SDD)** | `@fission-ai/openspec` 约束编码前契约设计与 6 项基线能力 Specs，沉淀完整变更归档样本并适配 Antigravity 工作流 | [config.yaml](openspec/config.yaml)<br>[specs](openspec/specs)<br>[archive](openspec/changes/archive) |

---

## 四、 关键架构权衡（Architectural Trade-offs / ADRs）

1. **为什么不用 `AgentExecutor` 而选用 `LangGraph 1.x` + Postgres Checkpointer？**
   商务谈判中涉及破底价审批（HITL），主管审批往往发生在数分钟甚至数小时后。内存型 `AgentExecutor` 无法跨请求持久化挂起状态；`LangGraph` 配合 `AsyncPostgresSaver` 可在 `interrupt()` 时把完整状态快照冻结进 PostgreSQL，容器重启后仍可通过 `Command(resume=...)` 原地恢复执行。
2. **为什么“算价”与“防越狱拦截”强制采用确定性 Python / SQL 工具，而非纯靠大模型 Prompt？**
   广告联盟场景下 `0.5%` 分佣差或 `channel_floor_quote` 泄密都是真金白银亏损。Prompt 约束是概率性的，唯有把刊例红线查询放进 SQL 确定性 Tool、把高危输入放进前置确定性 Guardrail 并在出站做正则兜底脱敏，才能保证 100% 红线兜底。
3. **为什么同时保留「站内甘特瀑布流」与「独立 Langfuse v4 控制台」，且不自行估算单次费用？**
   业务主管需要嵌入系统内的直观中文瀑布流与故障定位（直接点开参数与 Python Traceback），研发团队则需要原生的 Langfuse v4 + ClickHouse 长期留存、Score 趋势与多维筛选。针对 DeepSeek 存在峰谷时段与动态前缀缓存折扣，平台严格放弃本地猜价公式，改为 **100% 精确展示官方返回的 Token 拆解（未命中 / 缓存 / 输出 / 今日）与 `/user/balance` 实时账面余额**。
4. **为什么将对话 SSE 推理从 HTTP 响应生命周期中解耦，改用 Redis Streams + `active_run` 互斥锁？**
   如果在 FastAPI `StreamingResponse` 生成器内直接 `await graph.astream()`，一旦用户刷新页面、切走路由或网络闪断，连接取消会直接掐死后端协程，导致 PostgreSQL 留下“客户孤儿提问”，LangGraph Checkpoint 也可能残留半截未闭环的 `AIMessage(tool_calls)`。通过 [stream_manager.py](backend/app/agents/stream_manager.py) 将执行解耦为独立 `asyncio.Task` 并把每个阶段/Token 事件写入带 30 分钟 TTL 的 Redis Stream：被动断线后前端按 `after_id` 游标自动续连且多端共享 `active_run` 并发互斥锁（`409 Conflict`）；只有点击 **「停止生成」** 才显式取消任务、脱敏保存半截文本（`status="stopped"`）并用 `repair_dangling_tool_calls` 修复悬空工具调用，保证下一轮对话与 **「重新生成」** 绝不报错。

---

## 五、 快速启动与访问入口

### 本机 OrbStack 一键启动（复用本地 PG18 + Redis8）
```bash
export DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
docker start manga-postgres manga-redis
docker-compose up -d --build
```
*(若在无预装 PG/Redis 的新服务器部署，执行 `COMPOSE_PROFILES=infra docker-compose up -d --build` 自动拉起全套依赖)*

| 服务入口 | 访问地址 | 默认凭据 / 说明 |
| :--- | :--- | :--- |
| **AdNexus 主业务工作台** | http://localhost:3000 | 内置超管 `director@adnexus.cn` / 甲方 `chen@xingchen.tv` 一键切视角 |
| **自部署 Langfuse v4** | http://localhost:3001 | `director@adnexus.cn` / `AdNexus@2026`（项目 `adnexus-prod`） |
| **FastAPI OpenAPI 文档** | http://localhost:8000/docs | 全量后端接口调试 |
| **MCP Streamable HTTP** | http://localhost:3000/mcp | 支持 `GET` 服务发现与 `POST` JSON-RPC 2.0 协议调用 |

---

## 六、 面试 12 分钟现场演示剧本（5 幕流程）

1. **第一幕 · 智能商务 + 混合 RAG + 原生 HITL 特批（3 分钟）**：进入 `/chat-desk`，展示「星辰短剧 75% 分佣」如何触发 LangGraph `interrupt()` 冻结状态，主管点击批准特批后 Agent 立即用审批额度流式恢复答复并流转 CRM；同时演示输入越狱语句被安全护栏瞬间拦截。
2. **第二幕 · 独立混合 RAG 工作台与消融对比（2 分钟）**：打开 `/knowledge-rag`，展示 `bge-m3` + 中文 `BM25` + `bge-reranker-v2-m3` 四模式并行消融对比、`Chunk` 切片透视及 `public/internal` 角色隔离。
3. **第三幕 · 全链路可观测、故障演练与 Langfuse v4（3 分钟）**：打开 `/orchestrator`，展示 DeepSeek 官方实时余额、精准四段 Token、分页 Trace 流水与满高甘特瀑布流抽屉；点击 **「故障演练 → 模拟 Tool 参数异常中断」**，直接定位 `calculate_campaign_quote` 错误参数与 Traceback 并一键深链跳转 Langfuse v4。
4. **第四幕 · Golden Dataset 自动评测 + MCP 协议联调（2 分钟）**：在 `/orchestrator` 切换至 **「Golden 基准评测 (12 Cases)」** 点击一键回归，现场跑出 `Hit@3` / `HITL 100%` / `安全护栏 100%` 并同步 Langfuse Score；再进入 `/settings` 的 **「MCP 标准协议」** 标签页，直接发送 JSON-RPC `tools/call` 验证协议标准兼容。
5. **第五幕 · 异步风控联动与 PG18 RLS 多租户隔离（2 分钟）**：在 `/reports` 注入空耗异常，观察 SSE 拓扑流联动 `/crm` 自动生成风控 SOP；最后一键切到甲方 `陈总` 视角，证明渠道底价、毛利曲线与内部知识库在 PG18 内核层彻底隔离。

---

## 七、 面试官高频深挖 Top 10 标准应答指南

1. **长对话中直接裁剪旧消息，为什么容易导致 OpenAI/DeepSeek API 报 400 错误？你们怎么处理的？**
   > 当历史包含工具调用时，`AIMessage(tool_calls=[...])` 与后续 `ToolMessage` 必须成对出现；如果按固定条数 `messages[-N:]` 硬截断把 `AIMessage` 切掉而留下孤立 `ToolMessage`，API 会直接拒绝。我们在 [guardrails.py](backend/app/agents/guardrails.py) 实现了按“工具调用原子单元”打包裁剪的 `trim_and_summarize_messages`，溢出旧轮次自动提取摘要并滚存到 `LeadCustomer.long_term_memory`，保证裁剪窗口绝对合法。
2. **如何防止广告主通过 Prompt Injection 套取渠道成本底线 `channel_floor_quote` 或口头批准高分佣？**
   > 采用**三层纵深防御**：① 入口 `dispatcher_node` 做确定性越狱/套底价检测并短路拦截；② 运行中报价严格由 Python/SQL Tool 控制，大模型永远拿不到修改底价表的权限，超限强制 `interrupt()`；③ 出站经过 `sanitize_output_guardrail` 正则扫除底价关键词，确保即使模型异常输出也不会泄露敏感数值。
3. **怎么防止模型幻觉乱报价？**
   > 把算价决策彻底剥离出 LLM 概率生成，改为调用 `calculate_campaign_quote` 查询 PostgreSQL `pricing_policies` 表执行确定性校验，模型只负责收集槽位与润色表达。
4. **两阶段混合 RAG 相比单纯向量检索解决了什么具体问题？**
   > 广告联盟术语（如 `S2S`、`Postback`、`T+3`、`75%`、`CPE`）属于强字面专有名词，纯 Dense 向量容易漏召精确编号/字段；我们在 `Milvus 3.0.5` 上叠加了中文分词 `BM25` + `RRF` 融合双路召回，再送入 `bge-reranker-v2-m3` 交叉编码精排，在工作台的四模式消融面板可直观看到精排后的名次跃迁（`rank_delta`）。
5. **当线上流式输出（SSE）到一半主模型超时怎么办？用户会不会看到半截报错乱码？**
   > 我们在 [llm_gateway.py](backend/app/core/llm_gateway.py) 与 [sales_graph.py](backend/app/agents/sales_graph.py) 设计了 `on_reset` 回调：一旦主模型 `stream_with_failover` 中途异常，网关自动发送 `clear_draft_tokens` SSE 事件通知前端清空主模型残缺草稿，随即无感切换备用模型重新流式输出，并记录一条 `retried_fallback` 状态 Span 供运维审计。
6. **如何验证改动 Prompt 或切换模型（如换成 `deepseek-flash`）后没有导致核心能力退化？**
   > 通过内置的 `adnexus-golden-eval-v1` 自动化基准评测套件（[suite.py](backend/app/evals/suite.py)），涵盖 RAG `Hit@3 / MRR`、槽位提取、破底价 `interrupt()`、对抗越狱 4 个维度共 12 条回归用例，每次变更可一键运行并向 Langfuse v4 Trace 写回量化 `NUMERIC` Score。
7. **为什么既自己做 `/orchestrator` 抽屉，又接自部署 Langfuse v4？两者的关系是什么？**
   > **面向业务研发排障 vs 专业 LLMOps 平台分治**：业务团队需要零学习成本的中文多 Agent 协作拓扑 + 报错堆栈瀑布流抽屉；算法与工程排查需要 Langfuse v4 + ClickHouse 26.3 的 OTel 原始链路、Token 聚合和 Eval Score 留痕，二者共享同一套 `langfuse_trace_id` 一键跳转。
8. **为什么你们的 FinOps 不自己在代码里写死单价乘以 Token 展示费用？**
   > 以 `deepseek-flash` 为例，官方区分 Peak/Off-Peak 峰谷时段（最高 50% 折扣）与前缀 Cache Hit 阶梯折扣，本地写死刊例单价在多模型混合路由下必定失真。我们主动废弃本地估算金额，直接对接 DeepSeek 官方 `GET /user/balance` 实时查询准确余额，同时按官方 `usage` 精确展示 `未命中 / 缓存命中 / 输出 / 今日` 四段 Token。
9. **如何把现有 Agent 能力开放给 Cursor / Claude Desktop 等外部生态复用？**
   > 通过 [server.py](backend/app/mcp/server.py) 暴露标准的 MCP Streamable HTTP 协议端点（`/mcp`，遵循 `2025-03-26` JSON-RPC 2.0），将知识库检索、合规算价（脱敏版）和风控告警注册为带 JSON Schema 的标准 MCP Tools，外部客户端配好 JWT Header 即可即插即用，同时每次外部工具调用也会落入 Langfuse Trace。
10. **多租户 SaaS 如果后端 SQL 忘加 `WHERE tenant_id = ...` 怎么办？**
    > 我们在 PostgreSQL 18 启用了基于 `NOBYPASSRLS` 应用账号 `ad_saas_app` 的内核级 **Row-Level Security（行级安全策略）**，业务查询通过 `apply_rls_context` 在事务内设置 `app.current_tenant_id`，即使上层代码漏写条件，数据库内核也会强制拦截跨租户读取（测试集内已有专门隔离断言）。
11. **你们系统里 Elasticsearch、Milvus、PostgreSQL 三者是怎么分工协同的？有了 Milvus 内置 BM25 为什么还要引 ES？**
    > 三个存储引擎职责边界完全正交：**PG 18** 负责事务一致性、RLS 多租户行级隔离与 LangGraph 检查点冻结；**Milvus 3.0.5** 专注 1024 维 `bge-m3` 稠密向量 HNSW 近似检索；**Elasticsearch 8.17** 则弥补向量库在复杂企业全文检索上的短板——实现 `doc_title^3` 多字段权重提权、`match_phrase` 专有短语加权、服务端 `<mark>` 高亮摘要、`terms` 分类分面聚合，以及跨会话非结构化聊天记录多租户检索（非内部角色强制 `tenant_id` Term Filter）。在 [milvus_service.py](backend/app/rag/milvus_service.py) 中二者并行召回并在应用层通过 `RRF(k=60)` 跨引擎融合后送入 `bge-reranker-v2-m3` 精排，且任意时刻 ES 宕机均自动降级至 Milvus/PG，保证系统零单点故障。
12. **聊天过程中出现网络异常或页面刷新时，系统是如何四层容错保障状态不丢失的？**
    > 按链路边界分为四层防护：**① 发包前离线保护**：断网或首包未获 `run_id` 失败时保留输入草稿不清空，浏览器 `online` 恢复瞬间自动重刷并挂载；**② 流中闪断续传**：后台 `asyncio.Task` 与 HTTP 解耦，前端按 `after_id`（`stream_id`）指数退避续传 Redis Stream；**③ 刷新/多端自愈**：重启页面检测到 `active_run`（或并发 `409`）即自动挂接实时流并标示「断线已续连」，而点击「停止生成」才显式取消任务并用 `repair_dangling_tool_calls` 闭合悬空工具调用；**④ 网关主备容灾**：大模型流式中断通过 `clear_draft_tokens` 清空半截草稿后切至备选模型或确定性规则引擎。

---

## 八、 自动化测试验证
```bash
docker-compose exec -T backend uv run --no-sync pytest -v
```
涵盖 PG18 RLS 隔离、LangGraph `interrupt()/Command(resume)` 恢复、Milvus BM25+Dense+Rerank 检索、异常监控流转 CRM、SSE 流式接口、会话断线重连/Redis 续流与并发互斥/停止重生成、Elasticsearch 8.17 跨引擎 6 路异构 RAG 双写与多租户聊天全文检索隔离、RAG 角色权限隔离、Langfuse v4 Observations 落库、上下文边界裁剪与安全护栏、Golden Dataset 评测写分及 `/mcp` JSON-RPC 2.0 协议共 **16 项端到端集成测试**。

---

## 九、 AI-Native 规范驱动研发闭环（OpenSpec SDD Workflow）

针对 AI Coding 在复杂多 Agent 系统中容易出现的**“代码写前需求/架构漂移”**与**“改 Prompt 或升级模块后隐性能力退化”**两大痛点，AdNexus 构建了 **「前半程 OpenSpec SDD 契约 + 后半程 Golden Eval / Pytest 回归」双闭环工程体系**：

- **前半程（Spec-Driven 前置对齐）**：由 [config.yaml](openspec/config.yaml) 强制注入中文规范与四大不可违背红线（确定性算价、`channel_floor_quote` 零泄露、工具调用配对闭合、PG18 RLS 内核隔离）；任何新特性需先生成 `proposal.md`、`design.md`、Delta `specs/`（`### Requirement:` + `#### Scenario:`）与 `tasks.md` 经人类确认后再进入编码，完成验收后通过 `openspec archive` 合入基线规格库（示例见 [2026-12-14-chat-stream-durability](openspec/changes/archive/2026-12-14-chat-stream-durability)）。
- **后半程（Regression Gate 防退化）**：代码落地后必须同时通过 `openspec validate --all --strict`、`pnpm lint && pnpm build`、`pytest -v`（16 项端到端测试）与 `adnexus-golden-eval-v1`（12-Case Benchmark + Langfuse Score 回写）。

### 6 大核心能力基线规格映射（`openspec/specs/`）

| Capability ID | 核心契约覆盖 | 对应工程模块与验证用例 |
| :--- | :--- | :--- |
| `sales-agent-hitl` | 确定性刊例算价、`interrupt()/Command(resume)`、双向安全护栏、配对边界上下文裁剪 | [sales_graph.py](backend/app/agents/sales_graph.py), [guardrails.py](backend/app/agents/guardrails.py)<br>`test_langgraph_interrupt_and_command_resume` |
| `chat-stream-durability` | 后台 `asyncio.Task` 解耦、Redis Streams `after_id` 续流、`409` 互斥锁、显式 `/stop` 与 `/regenerate`、ES 多租户聊天高亮检索与离线保护 | [stream_manager.py](backend/app/agents/stream_manager.py), [chat.py](backend/app/api/v1/chat.py)<br>`test_chat_stream_disconnect_persistence_and_redis_replay`, `test_es_chat_message_search_and_tenant_isolation` |
| `hybrid-rag-knowledge` | `bge-m3` Dense ⊕ ES 8.17 多字段短语提权 ⊕ 中文 `BM25` + RRF + `bge-reranker` 6 路消融、双写同步与可见性隔离 | [milvus_service.py](backend/app/rag/milvus_service.py), [es_service.py](backend/app/rag/es_service.py), [knowledge.py](backend/app/api/v1/knowledge.py)<br>`test_es_knowledge_dual_write_heterogeneous_rag_and_visibility`, `test_knowledge_visibility_role_isolation` |
| `risk-monitor-crm` | PG18 `NOBYPASSRLS` 强制 RLS 行级隔离、异常流量盯盘与高意向 CRM SOP 自动派发 | [database.py](backend/app/core/database.py), [monitor_graph.py](backend/app/agents/monitor_graph.py)<br>`test_pg18_rls_tenant_isolation`, `test_anomaly_simulator_triggers_monitor_and_crm` |
| `llmops-golden-eval` | Langfuse v4 OTel 追踪、流式主备切换、官方 FinOps 透明计量、12-Case Golden 评测回写 Score | [llm_gateway.py](backend/app/core/llm_gateway.py), [suite.py](backend/app/evals/suite.py)<br>`test_golden_eval_suite_and_langfuse_scores` |
| `mcp-protocol-server` | 标准 MCP `2025-03-26` Streamable HTTP JSON-RPC 2.0 端点与底价脱敏审计 | [server.py](backend/app/mcp/server.py)<br>`test_mcp_streamable_http_jsonrpc_protocol` |

### 常用 OpenSpec CLI 与 Antigravity 工作流
```bash
# 查看所有活体基线规格 / 校验全库严格合规性
openspec list --specs
openspec show chat-stream-durability --type spec
openspec validate --all --strict

# 发起新变更（亦可在 Antigravity 中直接触发 /openspec-propose /openspec-apply-change /openspec-archive-change）
openspec new change <feature-name>
```
*(项目中已通过 `openspec init --tools antigravity --scope project` 在 [.agents/skills/](.agents/skills) 生成全部 7 个 Antigravity 协同技能。)*
