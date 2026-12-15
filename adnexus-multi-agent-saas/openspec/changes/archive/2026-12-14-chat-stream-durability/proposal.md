# 变更提案：智能商务对话 SSE 断线续流、并发互斥锁与显式停止重生成（chat-stream-durability）

## Why
此前 `/chat-desk` 的 `stream_customer_turn` 与 `stream_resume_pricing_approval` 直接在 FastAPI `StreamingResponse` 异步生成器内部执行 `graph.astream()`。由于客户消息在推流前已先 `commit` 入库，一旦用户在流式生成中途刷新浏览器、切换前端菜单或发生网络闪断，Uvicorn 会立即取消响应生成器协程并掐死后台推理，导致数据库遗留孤立客户提问，且 LangGraph Checkpoint 可能残留未闭环的 `AIMessage(tool_calls)` 进而引发后续对话网关 HTTP `400` 报错；同时前端缺乏主动「停止生成」与基于游标的断线续连能力，多标签页并发发送还会破坏同一 `thread_id` 状态。

## What Changes
- **后端任务解耦与 Redis Streams 事件总线**：新增 [stream_manager.py](backend/app/agents/stream_manager.py)，将对话与 HITL 审批恢复执行解耦为独立后台 `asyncio.Task`（绑定 `run_id`），通过 Redis Streams（`XADD/XREAD`，30 分钟 TTL）持久化事件并支持 `after_id` / `Last-Event-ID` 断点续流。
- **事件循环隔离与消息状态模型**：在 [redis_client.py](backend/app/core/redis_client.py) 增加按 `asyncio.get_running_loop()` 隔离的 `get_async_redis()`；在 `ChatMessage` 模型与幂等迁移 SQL 中新增 `status`（`completed | stopped | error`）。
- **单会话互斥锁与停/重接口**：在 [chat.py](backend/app/api/v1/chat.py) 对并发写入返回 HTTP `409 Conflict`（附 `active_run_id`），新增 `GET /runs/{run_id}/stream` 续连端点、`POST /stop` 显式中止端点及 `POST /regenerate/stream` 原地重生成端点。
- **悬空工具调用修复**：在 [guardrails.py](backend/app/agents/guardrails.py) 新增 `repair_dangling_tool_calls()` 并在 `trim_and_summarize_messages` 与取消清理逻辑中闭合悬空 `tool_calls`。
- **前端自动重连与交互升级**：在 [index.tsx](frontend/src/features/chat-desk/index.tsx) 实现 `streamWithAutoReconnect` 退避重连、页面刷新自动挂接 `active_run`（「断线已续连」徽标）以及「停止生成」与「重新生成」按钮。

## Capabilities

### New Capabilities
- `chat-stream-durability`: 智能商务对话工作台断线可续流后台运行生命周期、单会话并发互斥锁与显式停止/重生成能力。

### Modified Capabilities
- （无增量修改；作为完整能力沉淀进 `openspec/specs/chat-stream-durability/spec.md`）

## Impact
- **受影响后端模块**：[redis_client.py](backend/app/core/redis_client.py)、[agent.py](backend/app/models/agent.py)、[database.py](backend/app/core/database.py)、[guardrails.py](backend/app/agents/guardrails.py)、[stream_manager.py](backend/app/agents/stream_manager.py)、[sales_graph.py](backend/app/agents/sales_graph.py)、[chat.py](backend/app/api/v1/chat.py)。
- **受影响前端模块**：[index.tsx](frontend/src/features/chat-desk/index.tsx)。
- **安全与租户隔离影响**：`/runs/{run_id}/stream`、`/stop` 与 `/regenerate/stream` 均通过 `get_tenant_db` 在 PG18 RLS 上下文内鉴权；显式停止时已生成草稿必须经 `sanitize_output_guardrail` 脱敏后再落库。
- **Non-Goals**：不修改广告联盟现有刊例算价规则、不改动 Milvus 集合 Schema、不额外引入前端持久化 IndexedDB 缓存。
