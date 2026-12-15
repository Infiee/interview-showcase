# Technical Design: chat-search-ux-jump-and-grouping

## Architecture & Key Decisions

### 1. ES 正文强约束召回与标题加分
- 在 `ElasticsearchService.search_chat_messages` 中：
  - `bool.must`: `multi_match` 仅匹配 `["content", "content.std^1.2"]`，避免仅因 `session_title` 命中（如“新客户咨询”、“自动建档”）把大量不包含搜索词的 `system` 或无关消息召回。
  - `bool.should`: `match_phrase(content, slop=2, boost=2.5)` 与 `multi_match` 匹配 `["session_title^2", "session_title.std^1.8"]`，在正文命中前提下对短语连贯及标题相关性加分。
  - `highlight.fields`: 仅配置 `content` 与 `content.std`；`_collect_highlights` 同样只采集这两个字段。

### 2. 前端按会话分组与单消息选中态
- `groupedSearchHits` 通过 `useMemo` 遍历 `chatSearchRes?.hits`，按 `session_id` 保序聚合为 `{ session_id, session_title, hits }`，展示会话标题与 `{group.hits.length} 条命中` 徽标。
- 左侧命中卡片仅判断 `hit.message_id === focusedMessageId`，彻底消除“点一条亮一串”的误导交互。
- 保持搜索面板在点击命中卡片后继续展开，方便用户在多处结果间来回对比；在搜索框按下 `Escape` 或点击 `×` 时统一调用 `clearChatSearch()`（清空输入框、清 `focusedMessageId`、清 `activeHighlightTerm`）。

### 3. 锚点平滑居中滚动与流式抑制
- 为消息行绑定 `data-message-id={m.id}` 与 `messageRowRefs.current[m.id]`。
- 原底滚动 `useEffect` 在 `focusedMessageId && !isCurrentSessionStreaming` 时提前 return，防止 `detail` 加载后把视口拉回底部。
- 新增定位 `useEffect`（依赖 `focusedMessageId`、`activeSessionId`、`detail?.session?.id`、`detail?.messages.length`、`scrollNonce`）：当 `detail?.session?.id === activeSessionId` 且目标节点已挂载时，在 `requestAnimationFrame` 中调用 `el.scrollIntoView({ behavior: 'smooth', block: 'center' })`。
- 发送新消息、触发重新生成或点击普通会话队列项时清除 `focusedMessageId`，恢复正常实时对话滚底体验。

### 4. 安全关键词 `<mark>` 高亮与会话内匹配导航
- 使用纯 JSX 字符串切分 `renderTextWithQueryHighlight(text, highlightRegex)`，禁止 `dangerouslySetInnerHTML`。
- `buildChatHighlightRegex(query)` 严格使用单个外层捕获组 `(...)` 以便 `text.split(regex)` 后通过 `idx % 2 === 1` 识别匹配片段；对含 `%` 的词元（如 `75%`）支持 `75\s*%` 宽松空白匹配，防止中文排版空格导致无法高亮。
- 计算 `sessionMatchedIds`（当前会话正文中能匹配 `highlightRegex` 的有序消息 ID 集合），在消息区顶部展示「会话内匹配 X / N 处」与 `↑ 上一条` / `↓ 下一条` / `清除定位` 控制栏。
