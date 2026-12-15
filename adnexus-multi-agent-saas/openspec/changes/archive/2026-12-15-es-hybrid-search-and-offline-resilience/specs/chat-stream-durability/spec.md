## ADDED Requirements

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
