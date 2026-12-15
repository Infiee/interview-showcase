## 1. 数据模型与基础设施准备
- [x] 1.1 在 `backend/app/core/redis_client.py` 实现按运行事件循环隔离的 `get_async_redis()`，更新 `publish_orchestrator_event` 与健康探针
- [x] 1.2 在 `backend/app/models/agent.py` 与 `backend/app/core/database.py` 为 `chat_messages` 增加 `status` 字段（`completed | stopped | error`）
- [x] 1.3 在 `backend/app/agents/guardrails.py` 实现 `repair_dangling_tool_calls()` 并在 `trim_and_summarize_messages()` 入口强制配对清理

## 2. 后台任务解耦、互斥锁与流式 API
- [x] 2.1 新建 `backend/app/agents/stream_manager.py`，实现 `start_customer_turn_run`、`start_hitl_resume_run`、`stop_session_run`、`get_active_session_run` 与 `subscribe_run_events`
- [x] 2.2 更新 `backend/app/agents/sales_graph.py` 中的 `stream_customer_turn` 与 `stream_resume_pricing_approval` 统一委托至 `stream_manager`
- [x] 2.3 升级 `backend/app/api/v1/chat.py`：支持 `id:` + `X-Stream-Run-Id`、HTTP `409` 互斥检查、新增 `/runs/{run_id}/stream`、`/stop` 与 `/regenerate/stream` 接口

## 3. 前端自动重连与停/重交互
- [x] 3.1 重构 `frontend/src/features/chat-desk/index.tsx` 为 `streamWithAutoReconnect` 退避续连，支持 `409` 冲突接管及刷新自动挂接 `active_run`
- [x] 3.2 增加左侧队列 `生成中...` 状态、`断线已续连` 徽标、输入坞「停止生成」按钮、`已手动中止` 徽标与末轮「重新生成」按钮

## 4. 验收与回归门禁
- [x] 4.1 前端执行 `pnpm lint && pnpm build` 通过（0 errors, 0 warnings）
- [x] 4.2 后端新增 `test_chat_stream_disconnect_persistence_and_redis_replay` 与 `test_chat_session_mutex_stop_and_regenerate`，全量 `pytest -v` 全部 `14 passed`
- [x] 4.3 真实浏览器在 `/chat-desk` 完成显式「停止生成 → 重新生成 → 流式输出中途整页刷新自动续连并完整成稿」端到端实测（0 控制台报错、0 HTTP 异常）
