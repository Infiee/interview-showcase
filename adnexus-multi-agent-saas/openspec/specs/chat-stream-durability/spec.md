# chat-stream-durability Specification

## Purpose

定义 AdNexus 智能商务工作台（`stream_manager.py`、`chat.py`、`guardrails.py`、`chat-desk/index.tsx`）的流式断线重连与并发控制契约：将 LangGraph 流式生成从 HTTP 请求生命周期解耦至独立后台任务与 Redis Streams，支持刷新/网络抖动按 `after_id` 游标自动续流、单会话 `409` 并发互斥锁、显式「停止生成」保存半截内容并修复悬空 `tool_calls`，以及基于最近一条客户提问的原地「重新生成」。

## Requirements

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

### Requirement: Multi-Tenant Chat History Full-Text Search via Elasticsearch
系统 MUST 将持久化的 `ChatMessage` 实时同步索引至 Elasticsearch `adnexus_chat_messages` 索引并支持启动全量回填，同时暴露 `GET /api/v1/chat/messages/search` 接口为 `/chat-desk` 提供带 `<mark>` 高亮摘要的跨会话全文搜索；对于非内部角色（`advertiser`），ES 查询 MUST 强制按 `tenant_id` 执行 Term 隔离并在 ES 不可用时降级至受 PostgreSQL 18 RLS 保护的数据库查询。

#### Scenario: Tenant-isolated full-text chat search returns highlighted snippets
- **WHEN** 内部或广告主角色调用 `GET /api/v1/chat/messages/search?q=<keyword>` 或在 `/chat-desk` 左侧搜索框输入关键词
- **THEN** 系统 MUST 返回匹配的消息摘要（含 ES `<mark>` 高亮片段）、所属 `session_id` 与会话标题，供前端点击直达对应会话
- **AND** 若登录角色为 `advertiser`（如 `chen@xingchen.tv`），系统 MUST 仅返回所属租户的会话消息，MUST NOT 返回其他租户（如 `aurora_game`）的消息；若 ES 离线则 MUST 自动回退 `postgres_fallback`

### Requirement: Pre-Flight Offline Draft Preservation and Browser Online Auto-Resync
在流式发送请求尚未到达后端取得 `run_id` 前遇到浏览器断网或首包失败时，前端工作台 MUST 保留用户输入草稿不丢失，并监听浏览器网络状态自动感知恢复。

#### Scenario: Offline or pre-run failure preserves input text and online recovery auto-resyncs
- **WHEN** 浏览器触发 `offline` 事件处于离线态或 `POST /messages/stream` 在获取到 `run_id` 之前网络失败
- **THEN** `/chat-desk` MUST 显示离线状态提示条，且 MUST 保留（或恢复）用户输入框文本防止草稿丢失
- **AND** 当浏览器触发 `online` 事件恢复联网时，工作台 MUST 自动触发会话列表与当前会话消息刷新以重挂接任何后台活跃流

### Requirement: Session-Grouped Chat Search Navigation and Message-Level Scroll Positioning
系统 MUST 确保 `/chat-desk` 历史消息检索仅基于消息正文（`content` / `content.std`）召回并通过前端分组列表、单消息焦点定位、居中平滑滚动、内联关键词高亮与会话内上下跳转条完成闭环定位，MUST NOT 因仅命中会话标题召回无关消息或在点击某条命中时同时高亮整组会话结果。

#### Scenario: Content-constrained ES recall avoids title-only noise and left list groups by session with single-hit focus
- **WHEN** 用户在 `/chat-desk` 搜索栏输入关键词并触发 `GET /api/v1/chat/messages/search`
- **THEN** `search_chat_messages` MUST 将 `content` / `content.std` 放入 `bool.must` 约束命中，`session_title` 与短语匹配仅作 `bool.should` 相关性加分，`highlight` MUST 仅提取正文字段片段
- **AND** `/chat-desk` 左侧结果列表 MUST 按 `session_id` 分组并展示会话标题及 `{N} 条命中` 计数，点击单条命中后仅高亮 `hit.message_id === focusedMessageId` 这一条卡片且保持搜索面板展开

#### Scenario: Clicking a hit scrolls target bubble to center, highlights matches safely, and supports in-session prev/next navigation
- **WHEN** 用户点击左侧分组中的任意命中消息，或在「会话内匹配 X / N 处」工具条点击 `↑ 上一条` / `↓ 下一条`
- **THEN** 消息区 MUST 抑制非流式状态下的自动滚底，待目标会话消息挂载完成后将 `[data-message-id="<focusedMessageId>"]` 平滑滚动居中，并为该气泡渲染聚焦边框与「当前定位」徽标
- **AND** 当前会话所有匹配正文 MUST 使用纯 JSX 安全拆分渲染 `<mark>` 关键词高亮（禁止 `dangerouslySetInnerHTML`），且在搜索框按 `Esc` 或点击 `×` 时 MUST 退出搜索并清除消息定位状态
