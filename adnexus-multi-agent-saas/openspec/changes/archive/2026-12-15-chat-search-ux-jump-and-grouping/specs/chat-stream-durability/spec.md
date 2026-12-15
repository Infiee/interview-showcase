## ADDED Requirements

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
