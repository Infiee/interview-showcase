# 架构设计：chat-stream-durability（后台解耦、Redis Streams 续流与停/重修复）

## Context
AdNexus 智能商务工作台涉及多步 Tool Calling（Milvus 混合 RAG 检索 + PostgreSQL 刊例校验）及大模型长文本逐字流式输出（平均耗时 3~12 秒）。此前前后端强耦合在同一 HTTP 长连接生命周期内，任何路由切换或页面刷新都会造成状态丢失或检查点损坏。

## Goals / Non-Goals
- **Goals**:
  1. HTTP 连接断开（刷新页面、切路由、网络抖动）绝不取消后端 Agent 推理，任务完整跑完并落库。
  2. 浏览器恢复后依据 `after_id`（`stream_id`）无缝回放已缓冲进度并衔接实时 Token，已结束任务直接展示数据库成品。
  3. 用户显式点击「停止生成」时精确区分被动断线与主动中止，脱敏落库半截回复并修复 LangGraph 检查点配对一致性，支持一键「重新生成」。
  4. 同一会话通过 Redis 原子锁杜绝并发写坏检查点，并返回 HTTP `409 Conflict`。
- **Non-Goals**:
  - 暂不支持跨多个独立后端进程之间的内存 `asyncio.Task.cancel()` 广播（当前 `adnexus-backend` 为单 Worker 异步实例，跨容器重启后通过探活自动释放残留锁）。

## Decisions
1. **独立 `asyncio.Task` + Redis Streams（`XADD/XREAD`）替代请求内生成器**
   - 每个轮次分配 `run_id`，启动后即写 `ack` 事件进入 `adnexus:chat:run_stream:{run_id}`（`MAXLEN ~ 5000`，TTL 30 分钟），状态元数据存入 `adnexus:chat:run_meta:{run_id}`。
   - SSE 订阅端 `subscribe_run_events` 仅消费流；客户端 `is_disconnected()` 或页面卸载 `AbortController.abort()` 仅退出订阅循环，不取消后台 Task。
2. **按事件循环隔离的异步 Redis 客户端（`WeakKeyDictionary`）**
   - `pytest-asyncio` 默认按函数级作用域重建 event loop；使用 `get_async_redis()` 按当前运行 loop 缓存连接池，避免测试与生产多 loop 触发 `RuntimeError: Event loop is closed`。
3. **锁获取与 HTTP `409` 校验前置到 `StreamingResponse` 之前**
   - 在 FastAPI 路由层进入 `StreamingResponse` 之前先通过 `SET ... NX EX 300` 抢占 `adnexus:chat:session_active:{session_id}`；若存在活跃任务直接抛出 `SessionBusyError` 返回真实 HTTP `409`（带 `active_run_id`），使前端自动转为订阅现有流。
4. **双保险修复悬空 `tool_calls`**
   - 主动取消进入 `except asyncio.CancelledError:` 后，先检查快照尾部是否存在未配对的 `AIMessage(tool_calls)`，调用 `aupdate_state(..., as_node="tools")` 补齐取消占位 `ToolMessage`；同时在 `trim_and_summarize_messages` 入口前置执行 `repair_dangling_tool_calls()` 兜底。

## Risks / Trade-offs
- **Redis 短暂失联风险**：若 Redis 不可用则 `start_*_run` 会快速失败并释放锁，避免产生无保护并发推理；单会话互斥锁设有 300s 自动过期与进程内 `_active_tasks` 存活双检，防止容器异常重启引发永久死锁。
