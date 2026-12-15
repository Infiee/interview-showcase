## ADDED Requirements

### Requirement: Decoupled Background Run Lifecycle and Redis Streams Cursor Replay
系统 MUST 将对话生成（`customer_turn` / `regenerate`）与 HITL 审批恢复（`hitl_resume`）解耦为绑定唯一 `run_id` 的独立后台 `asyncio.Task`，并将全量阶段、工具及 Token 事件写入 Redis Streams；客户端被动断开连接 MUST NOT 中止后台推理任务或阻止结果持久化。

#### Scenario: Page refresh or HTTP disconnect during streaming preserves execution and supports cursor replay
- **WHEN** 客户端在收到 `ack`（含 `X-Stream-Run-Id` 与 `stream_id`）及前置阶段事件后主动断开 HTTP 连接或执行整页刷新
- **THEN** 后端后台任务 MUST 继续执行至完成并将最终 `ChatMessage` 持久化到 PostgreSQL，同时把全部流式事件保留在 30 分钟 TTL 的 Redis Stream 中
- **AND** 客户端携带 `after_id` 重连 `GET /api/v1/chat/sessions/{session_id}/runs/{run_id}/stream` MUST 不重复接收游标之前的事件，并完整接收剩余事件直至 `done` 终态

### Requirement: Single-Session Active Run Mutex and Multi-Tab Reattachment
同一 `ChatSession` 在任一时刻 MUST 仅允许存在一个活跃后台流式任务（通过 Redis 原子互斥锁控制），并在重连或多标签页打开时自动挂载同步。

#### Scenario: Concurrent send returns HTTP 409 and UI auto-attaches to active_run
- **WHEN** 目标会话存在处于 `running` 状态的 `active_run` 时，客户端再次并发调用 `/messages/stream`、`/approve/stream` 或 `/regenerate/stream`
- **THEN** 后端 MUST 在创建 SSE 响应前直接返回 HTTP `409 Conflict` 及 `active_run_id`
- **AND** 前端刷新或检测到 `session.active_run`（或捕获 `409`）时 MUST 自动订阅该活跃流，展示「生成中...」与「断线已续连」标识并锁定输入框防止重复发送

### Requirement: Explicit User Stop, Checkpoint Pair-Safety and In-Place Regenerate
系统 MUST 区分被动断线与用户主动点击「停止生成」，显式停止时 MUST 清理悬空工具调用、脱敏保存半截内容，并支持针对中止/失败/孤立轮次一键原地重新生成。

#### Scenario: Explicit stop persists sanitized partial message and keeps checkpoint pair-safe
- **WHEN** 用户在流式生成过程中点击「停止生成」触发 `POST /api/v1/chat/sessions/{session_id}/stop`
- **THEN** 后台任务 MUST 响应 `CancelledError`：若已产出部分文本则经 `sanitize_output_guardrail` 脱敏保存（否则保存占位提示），写入 `status="stopped"` 的 `ChatMessage` 并记录 `StreamStoppedByUser` 日志
- **AND** 若取消时状态机尾部存在未闭合的 `AIMessage(tool_calls)`，系统及 `repair_dangling_tool_calls` MUST 自动补齐取消占位 `ToolMessage`，确保下轮提问不触发 HTTP `400`

#### Scenario: One-click regenerate replaces stopped reply without duplicating customer message
- **WHEN** 用户针对 `status="stopped"` 或 `status="error"` 的末轮回复点击「重新生成」调用 `POST /api/v1/chat/sessions/{session_id}/regenerate/stream`
- **THEN** 后端 MUST 清除该轮末尾的中止/异常占位回复并基于最近一条客户提问重新启动 `regenerate` 流式任务，且 MUST NOT 重复插入客户提问消息
