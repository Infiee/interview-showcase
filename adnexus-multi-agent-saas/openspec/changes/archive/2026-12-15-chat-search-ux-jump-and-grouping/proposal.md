# Change Proposal: chat-search-ux-jump-and-grouping

## Why

当前 `/chat-desk` 的 Elasticsearch 对话全文检索存在三项交互缺陷：
1. **搜索结果高亮泛滥**：左侧结果列表按 `hit.session_id === activeSessionId` 高亮，导致同一会话内的多条命中卡片同时呈高亮选中态。
2. **仅命中标题产生的“假高亮”噪音**：ES `search_chat_messages` 将 `session_title` 与 `content` 放在同一 `bool.should` 中，当仅会话标题包含检索词而消息正文不含该词时，系统提示/无关消息也会被召回并展示“内容原文”。
3. **点击命中后无消息定位与上下文导航**：点击某条命中仅切换 `selectedId`，消息区仍因 `messagesEndRef.scrollIntoView()` 自动滚到底部，未滚动至命中消息气泡，气泡内也无关键词高亮与会话内多处命中跳转控制。

## What Changes

- **Backend (`backend/app/rag/es_service.py`, `backend/app/api/v1/chat.py`)**：
  - `search_chat_messages` 将 `content` / `content.std` 的 `multi_match` 放入 `bool.must`（保证只召回消息正文真正命中的消息）；`match_phrase(content)` 与 `session_title` / `session_title.std` 保留在 `bool.should` 作为相关性加分项。
  - ES `highlight.fields` 与 `_collect_highlights` 收敛至 `("content", "content.std")`，不再因仅命中标题而返回完整正文冒充高亮。
  - 将 `search_chat_messages` 与 `GET /api/v1/chat/messages/search` 默认 `limit` 提升至 `30`（上限 `50`），确保前端按会话分组展示不因条数过少截断。
- **Frontend (`frontend/src/features/chat-desk/index.tsx`)**：
  - 左侧搜索结果按 `session_id` 分组聚合展示（会话标题 + `{N} 条命中` 徽标 + 下属单条命中卡片）。
  - 选中态改为单消息粒度（`hit.message_id === focusedMessageId`），同一会话内不再同时高亮多条卡片。
  - 消息列表渲染 `[data-message-id={m.id}]` DOM 锚点；当 `focusedMessageId` 激活且当前会话非流式生成中，抑制自动滚到底部，待 `detail?.session?.id === activeSessionId` 挂载目标节点后平滑滚动居中（`scrollIntoView({ behavior: 'smooth', block: 'center' })`）。
  - 为目标消息气泡添加 Clay 聚焦环（`ring-2 ring-[var(--brand-clay)]`）与「当前定位」徽标，并在会话内所有命中消息正文中以安全 JSX 切分（无 `dangerouslySetInnerHTML`）渲染 `<mark>` 关键词高亮。
  - 消息列表顶部新增「会话内匹配 X / N 处」跳转条，支持 `↑ 上一条`、`↓ 下一条` 循环定位与「清除定位」；左侧保持搜索结果不自动关闭，支持按 `Esc` 或点击 `×` 一键退出搜索并清除定位。

## Impact

- Affected specs: `chat-stream-durability` (Delta `ADDED`)
- Affected code:
  - `backend/app/rag/es_service.py`
  - `backend/app/api/v1/chat.py`
  - `backend/tests/test_core_flows.py`
  - `frontend/src/features/chat-desk/index.tsx`
