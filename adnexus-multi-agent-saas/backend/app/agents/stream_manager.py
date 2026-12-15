import asyncio
import json
import logging
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.types import Command
from sqlalchemy import delete, desc, select

from app.agents.checkpointer import checkpointer_manager
from app.agents.dispatch_logger import emit_dispatch_log
from app.agents.guardrails import sanitize_output_guardrail
from app.core.database import AsyncSessionLocal
from app.core.langfuse_tracing import langfuse_trace_context, make_langfuse_trace_id
from app.core.redis_client import get_async_redis
from app.models.agent import ChatMessage, ChatSession
from app.models.crm import LeadCustomer
from app.rag.es_service import es_service

logger = logging.getLogger(__name__)

_ACTIVE_LOCK_TTL_SEC = 300
_RUN_META_TTL_SEC = 1800
_RUN_STREAM_TTL_SEC = 1800
_TERMINAL_STATUSES = {"completed", "interrupted", "stopped", "error"}

_active_tasks: dict[str, asyncio.Task[None]] = {}
_task_loops: dict[str, asyncio.AbstractEventLoop] = {}


class SessionBusyError(Exception):
    """同一会话已有正在执行的流式任务时抛出，映射为 HTTP 409 Conflict."""

    def __init__(self, session_id: str, active_run_id: str) -> None:
        self.session_id = session_id
        self.active_run_id = active_run_id
        super().__init__(f"Session {session_id} already has an active run {active_run_id}")


def _active_lock_key(session_id: uuid.UUID | str) -> str:
    return f"adnexus:chat:session_active:{session_id}"


def _run_meta_key(run_id: str) -> str:
    return f"adnexus:chat:run_meta:{run_id}"


def _run_stream_key(run_id: str) -> str:
    return f"adnexus:chat:run_stream:{run_id}"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


async def get_run_meta(run_id: str) -> dict[str, Any] | None:
    redis = get_async_redis()
    raw = await redis.get(_run_meta_key(run_id))
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


async def _set_run_meta(meta: dict[str, Any]) -> None:
    redis = get_async_redis()
    await redis.set(
        _run_meta_key(meta["run_id"]),
        json.dumps(meta, ensure_ascii=False, default=str),
        ex=_RUN_META_TTL_SEC,
    )


async def _update_run_status(run_id: str, status: str) -> None:
    meta = await get_run_meta(run_id)
    if meta is not None:
        meta["status"] = status
        meta["updated_at"] = _now_iso()
        await _set_run_meta(meta)


async def _release_active_lock(session_id: uuid.UUID | str, run_id: str) -> None:
    redis = get_async_redis()
    lock_key = _active_lock_key(session_id)
    try:
        current = await redis.get(lock_key)
        if current == run_id:
            await redis.delete(lock_key)
    except Exception as exc:
        logger.debug("Release active lock failed (%s): %s", lock_key, exc)


async def get_active_session_run(session_id: uuid.UUID | str) -> dict[str, Any] | None:
    """检查会话是否存在真正活跃的后台流式任务；若残留死锁则自动清理."""
    redis = get_async_redis()
    lock_key = _active_lock_key(session_id)
    active_run_id = await redis.get(lock_key)
    if not active_run_id:
        return None

    meta = await get_run_meta(active_run_id)
    if meta is None or meta.get("status") != "running":
        await _release_active_lock(session_id, active_run_id)
        return None

    task = _active_tasks.get(active_run_id)
    loop = _task_loops.get(active_run_id)
    if task is None or task.done() or (loop is not None and loop.is_closed()):
        await _update_run_status(active_run_id, "error")
        await _release_active_lock(session_id, active_run_id)
        return None

    return {
        "run_id": meta["run_id"],
        "kind": meta.get("kind", "customer_turn"),
        "status": meta.get("status", "running"),
        "started_at": meta.get("started_at", _now_iso()),
    }


async def _append_stream_event(
    run_id: str,
    session_id: str,
    event: dict[str, Any],
    *,
    is_terminal: bool = False,
) -> str:
    redis = get_async_redis()
    enriched = dict(event)
    enriched["run_id"] = run_id
    stream_key = _run_stream_key(run_id)
    entry_id = await redis.xadd(
        stream_key,
        {"payload": json.dumps(enriched, ensure_ascii=False, default=str)},
        maxlen=5000,
        approximate=True,
    )
    await redis.expire(stream_key, _RUN_STREAM_TTL_SEC)

    if not is_terminal:
        lock_key = _active_lock_key(session_id)
        try:
            if await redis.get(lock_key) == run_id:
                await redis.expire(lock_key, _ACTIVE_LOCK_TTL_SEC)
        except Exception:
            pass
        meta = await get_run_meta(run_id)
        if meta is not None and meta.get("status") == "running":
            meta["updated_at"] = _now_iso()
            await _set_run_meta(meta)

    return str(entry_id)


async def _repair_graph_checkpoint_on_cancel(graph: Any, config: dict[str, Any]) -> None:
    """若取消时最后一个 AIMessage 带有未闭环的 tool_calls，补齐取消占位 ToolMessage 保护检查点."""
    try:
        snapshot = await graph.aget_state(config)
        if not snapshot or not getattr(snapshot, "values", None):
            return
        messages = list(snapshot.values.get("messages") or [])
        if not messages:
            return

        # 找到最后一个非 ToolMessage
        last_ai_idx: int | None = None
        for idx in range(len(messages) - 1, -1, -1):
            msg = messages[idx]
            if isinstance(msg, ToolMessage):
                continue
            if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
                last_ai_idx = idx
            break

        if last_ai_idx is None:
            return

        ai_msg = messages[last_ai_idx]
        tool_calls = list(getattr(ai_msg, "tool_calls", None) or [])
        existing_ids = {
            str(getattr(m, "tool_call_id", "") or "")
            for m in messages[last_ai_idx + 1 :]
            if isinstance(m, ToolMessage)
        }
        missing_msgs = [
            ToolMessage(
                content='{"status": "cancelled", "reason": "上一轮工具调用已被手动中止"}',
                tool_call_id=str(tc["id"]),
                name=str(tc.get("name") or "cancelled_tool"),
            )
            for tc in tool_calls
            if tc.get("id") and str(tc["id"]) not in existing_ids
        ]
        if missing_msgs:
            await graph.aupdate_state(config, {"messages": missing_msgs}, as_node="tools")
    except Exception as exc:
        logger.debug("Repair checkpoint on cancel skipped: %s", exc)


async def _acquire_session_lock_or_raise(session_id: uuid.UUID) -> tuple[str, str]:
    existing = await get_active_session_run(session_id)
    if existing:
        raise SessionBusyError(str(session_id), existing["run_id"])

    run_id = f"run_{uuid.uuid4().hex[:16]}"
    redis = get_async_redis()
    lock_key = _active_lock_key(session_id)
    acquired = await redis.set(lock_key, run_id, nx=True, ex=_ACTIVE_LOCK_TTL_SEC)
    if not acquired:
        current_id = (await redis.get(lock_key)) or ""
        raise SessionBusyError(str(session_id), current_id)
    return run_id, lock_key


async def _run_sales_turn_task(
    run_id: str,
    sess_snapshot: dict[str, Any],
    user_content: str,
    lead_memory: str,
) -> None:
    from app.agents.sales_graph import _persist_graph_outcome, build_sales_graph

    sess_id: uuid.UUID = sess_snapshot["id"]
    sess_id_str = str(sess_id)
    tenant_uuid = uuid.UUID(sess_snapshot["tenant_id"])
    thread_id = sess_snapshot["thread_id"]

    draft_tokens: list[str] = []
    completed_tools: list[dict[str, Any]] = []
    latest_citations: list[dict[str, Any]] = list(sess_snapshot.get("rag_citations") or [])
    latest_profile: dict[str, Any] = dict(sess_snapshot.get("extracted_profile") or {})
    latest_intent: str = str(sess_snapshot.get("intent_level") or "B")

    if sess_snapshot["mode"] == "human_takeover":
        outcome = {
            "mode": "human_takeover",
            "pending_interrupt": None,
            "assistant_reply": None,
        }
        await _update_run_status(run_id, "completed")
        await _release_active_lock(sess_id_str, run_id)
        await _append_stream_event(run_id, sess_id_str, {"type": "done", **outcome}, is_terminal=True)
        return

    saver = await checkpointer_manager.startup()
    graph = build_sales_graph(saver)
    lf_trace_id = make_langfuse_trace_id()
    trace_id = f"tr_sales_{lf_trace_id[:10]}"

    input_state: dict[str, Any] = {
        "messages": [HumanMessage(content=user_content)],
        "trace_id": trace_id,
        "langfuse_trace_id": lf_trace_id,
        "tenant_id": sess_snapshot["tenant_id"],
        "session_id": sess_id_str,
        "lead_id": sess_snapshot["lead_id"],
        "customer_name": sess_snapshot["title"],
        "long_term_memory": lead_memory,
        "extracted_profile": sess_snapshot["extracted_profile"],
        "rag_citations": sess_snapshot["rag_citations"],
        "intent_level": sess_snapshot["intent_level"],
        "handoff_triggered": False,
        "tool_trace": [],
    }
    final_state: dict[str, Any] = dict(input_state)
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "metadata": {
            "langfuse_user_id": sess_snapshot["tenant_id"],
            "langfuse_session_id": thread_id,
            "langfuse_tags": ["sales_agent", "sse_stream"],
        },
    }

    try:
        async with langfuse_trace_context(
            name="sales_agent_stream_turn",
            trace_id=lf_trace_id,
            as_type="agent",
            user_id=sess_snapshot["tenant_id"],
            session_id=thread_id,
            tags=["sales_agent", "sse_stream"],
            input_data={"message": user_content, "title": sess_snapshot["title"], "run_id": run_id},
        ) as lf_ctx:
            if lf_ctx.callback_handler is not None:
                config["callbacks"] = [lf_ctx.callback_handler]

            async for mode, chunk in graph.astream(input_state, config=config, stream_mode=["custom", "values"]):
                if mode == "custom" and isinstance(chunk, dict):
                    ev_type = chunk.get("type")
                    if ev_type == "token":
                        draft_tokens.append(str(chunk.get("delta") or ""))
                    elif ev_type == "clear_draft_tokens":
                        draft_tokens.clear()
                    elif ev_type == "tool_end":
                        completed_tools.append(
                            {
                                "tool": chunk.get("tool"),
                                "latency_ms": chunk.get("latency_ms", 0),
                            }
                        )
                    elif ev_type == "profile":
                        if isinstance(chunk.get("extracted_profile"), dict):
                            latest_profile = dict(chunk["extracted_profile"])
                        if chunk.get("intent_level"):
                            latest_intent = str(chunk["intent_level"])
                    elif ev_type == "citations" and isinstance(chunk.get("citations"), list):
                        latest_citations = list(chunk["citations"])
                    await _append_stream_event(run_id, sess_id_str, chunk)
                elif mode == "values" and isinstance(chunk, dict):
                    final_state = chunk

            outcome = await _persist_graph_outcome(sess_id, thread_id, graph, final_state)
            lf_ctx.update(output=outcome)

        terminal_status = "interrupted" if outcome.get("mode") == "pending_approval" else "completed"
        await _update_run_status(run_id, terminal_status)
        await _release_active_lock(sess_id_str, run_id)
        await _append_stream_event(run_id, sess_id_str, {"type": "done", **outcome}, is_terminal=True)

    except asyncio.CancelledError:
        await _repair_graph_checkpoint_on_cancel(graph, config)
        partial_raw = "".join(draft_tokens).strip()
        if partial_raw:
            cleaned_partial, _ = sanitize_output_guardrail(partial_raw)
            saved_content = cleaned_partial
        else:
            saved_content = "*(本次生成已在思考或工具调用阶段手动中止)*"

        stopped_msg: ChatMessage | None = None
        stopped_sess_title = sess_snapshot["title"]
        async with AsyncSessionLocal() as db:
            sess = (await db.execute(select(ChatSession).where(ChatSession.id == sess_id))).scalar_one_or_none()
            if sess is not None:
                stopped_sess_title = sess.title
                sess.mode = "agent_auto"
                sess.pending_interrupt = None
                sess.extracted_profile = latest_profile
                sess.intent_level = latest_intent
                stopped_msg = ChatMessage(
                    tenant_id=sess.tenant_id,
                    session_id=sess.id,
                    sender_type="agent",
                    sender_name="商务对话Agent",
                    content=saved_content,
                    tool_calls=completed_tools or None,
                    citations=latest_citations or None,
                    status="stopped",
                )
                db.add(stopped_msg)
                await db.commit()
        if stopped_msg is not None:
            try:
                await es_service.index_chat_message(
                    message_id=stopped_msg.id,
                    session_id=sess_id,
                    tenant_id=tenant_uuid,
                    session_title=stopped_sess_title,
                    sender_type=stopped_msg.sender_type,
                    sender_name=stopped_msg.sender_name,
                    content=stopped_msg.content,
                    status="stopped",
                    created_at=stopped_msg.created_at,
                )
            except Exception:
                pass

        try:
            await emit_dispatch_log(
                trace_id=trace_id,
                tenant_id=tenant_uuid,
                session_id=sess_id,
                source_agent="调度中枢",
                target_agent="商务对话Agent",
                event_type="StreamStoppedByUser",
                span_type="guardrail",
                step_name="用户主动中止流式生成",
                status="stopped",
                model_used="stream-lifecycle",
                langfuse_trace_id=lf_trace_id,
                payload={"run_id": run_id, "partial_chars": len(saved_content)},
            )
        except Exception:
            pass

        await _update_run_status(run_id, "stopped")
        await _release_active_lock(sess_id_str, run_id)
        await _append_stream_event(
            run_id,
            sess_id_str,
            {
                "type": "stopped",
                "mode": "agent_auto",
                "partial_reply": saved_content,
            },
            is_terminal=True,
        )
        raise

    except Exception as exc:
        logger.exception("Background sales stream run %s failed: %s", run_id, exc)
        err_msg = str(exc) or type(exc).__name__
        err_row: ChatMessage | None = None
        err_sess_title = sess_snapshot["title"]
        try:
            async with AsyncSessionLocal() as db:
                sess = (await db.execute(select(ChatSession).where(ChatSession.id == sess_id))).scalar_one_or_none()
                if sess is not None:
                    err_sess_title = sess.title
                    sess.mode = "agent_auto"
                    sess.pending_interrupt = None
                    err_row = ChatMessage(
                        tenant_id=sess.tenant_id,
                        session_id=sess.id,
                        sender_type="agent",
                        sender_name="商务对话Agent",
                        content=f"*(本轮生成异常中断：{err_msg})*",
                        tool_calls=completed_tools or None,
                        citations=latest_citations or None,
                        status="error",
                    )
                    db.add(err_row)
                    await db.commit()
            if err_row is not None:
                await es_service.index_chat_message(
                    message_id=err_row.id,
                    session_id=sess_id,
                    tenant_id=tenant_uuid,
                    session_title=err_sess_title,
                    sender_type=err_row.sender_type,
                    sender_name=err_row.sender_name,
                    content=err_row.content,
                    status="error",
                    created_at=err_row.created_at,
                )
        except Exception:
            pass
        await _update_run_status(run_id, "error")
        await _release_active_lock(sess_id_str, run_id)
        await _append_stream_event(
            run_id,
            sess_id_str,
            {"type": "error", "message": err_msg},
            is_terminal=True,
        )
    finally:
        _active_tasks.pop(run_id, None)
        _task_loops.pop(run_id, None)
        await _release_active_lock(sess_id_str, run_id)


async def _run_hitl_resume_task(
    run_id: str,
    sess_snapshot: dict[str, Any],
    approved: bool,
    approved_rate: float | None,
    supervisor_note: str,
) -> None:
    from app.agents.sales_graph import _persist_graph_outcome, build_sales_graph

    sess_id: uuid.UUID = sess_snapshot["id"]
    sess_id_str = str(sess_id)
    tenant_uuid = uuid.UUID(sess_snapshot["tenant_id"])
    thread_id = sess_snapshot["thread_id"]

    draft_tokens: list[str] = []
    completed_tools: list[dict[str, Any]] = []
    latest_citations: list[dict[str, Any]] = list(sess_snapshot.get("rag_citations") or [])
    latest_profile: dict[str, Any] = dict(sess_snapshot.get("extracted_profile") or {})
    latest_intent: str = str(sess_snapshot.get("intent_level") or "S")

    saver = await checkpointer_manager.startup()
    graph = build_sales_graph(saver)
    lf_trace_id = make_langfuse_trace_id()
    trace_id = f"tr_res_{lf_trace_id[:10]}"

    resume_payload = {
        "approved": approved,
        "approved_rate": approved_rate,
        "supervisor_note": supervisor_note,
    }

    fallback_state: dict[str, Any] = {
        "extracted_profile": latest_profile,
        "rag_citations": latest_citations,
        "intent_level": latest_intent,
        "lead_id": sess_snapshot["lead_id"],
        "trace_id": trace_id,
        "langfuse_trace_id": lf_trace_id,
    }
    final_state: dict[str, Any] = dict(fallback_state)
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "metadata": {
            "langfuse_user_id": sess_snapshot["tenant_id"],
            "langfuse_session_id": thread_id,
            "langfuse_tags": ["sales_agent", "hitl_resume"],
        },
    }

    try:
        await emit_dispatch_log(
            trace_id=trace_id,
            tenant_id=tenant_uuid,
            session_id=sess_id,
            source_agent="主管审批兜底(HITL)",
            target_agent="商务对话Agent",
            event_type="ApprovalResumed",
            span_type="guardrail",
            step_name="主管审批结果恢复状态机",
            status="success",
            model_used="langgraph-command-resume",
            langfuse_trace_id=lf_trace_id,
            payload=resume_payload,
            input_payload=resume_payload,
        )

        async with langfuse_trace_context(
            name="sales_agent_hitl_stream_resume",
            trace_id=lf_trace_id,
            as_type="agent",
            user_id=sess_snapshot["tenant_id"],
            session_id=thread_id,
            tags=["sales_agent", "hitl_resume", "sse_stream"],
            input_data={**resume_payload, "run_id": run_id},
        ) as lf_ctx:
            if lf_ctx.callback_handler is not None:
                config["callbacks"] = [lf_ctx.callback_handler]

            async for mode, chunk in graph.astream(
                Command(resume=resume_payload), config=config, stream_mode=["custom", "values"]
            ):
                if mode == "custom" and isinstance(chunk, dict):
                    ev_type = chunk.get("type")
                    if ev_type == "token":
                        draft_tokens.append(str(chunk.get("delta") or ""))
                    elif ev_type == "clear_draft_tokens":
                        draft_tokens.clear()
                    elif ev_type == "tool_end":
                        completed_tools.append(
                            {
                                "tool": chunk.get("tool"),
                                "latency_ms": chunk.get("latency_ms", 0),
                            }
                        )
                    elif ev_type == "profile":
                        if isinstance(chunk.get("extracted_profile"), dict):
                            latest_profile = dict(chunk["extracted_profile"])
                        if chunk.get("intent_level"):
                            latest_intent = str(chunk["intent_level"])
                    elif ev_type == "citations" and isinstance(chunk.get("citations"), list):
                        latest_citations = list(chunk["citations"])
                    await _append_stream_event(run_id, sess_id_str, chunk)
                elif mode == "values" and isinstance(chunk, dict):
                    final_state = chunk

            outcome = await _persist_graph_outcome(sess_id, thread_id, graph, final_state)
            lf_ctx.update(output=outcome)

        terminal_status = "interrupted" if outcome.get("mode") == "pending_approval" else "completed"
        await _update_run_status(run_id, terminal_status)
        await _release_active_lock(sess_id_str, run_id)
        await _append_stream_event(run_id, sess_id_str, {"type": "done", **outcome}, is_terminal=True)

    except asyncio.CancelledError:
        await _repair_graph_checkpoint_on_cancel(graph, config)
        partial_raw = "".join(draft_tokens).strip()
        if partial_raw:
            cleaned_partial, _ = sanitize_output_guardrail(partial_raw)
            saved_content = cleaned_partial
        else:
            saved_content = "*(主管审批恢复回复已在生成阶段手动中止)*"

        stopped_msg: ChatMessage | None = None
        stopped_sess_title = sess_snapshot.get("title", "")
        async with AsyncSessionLocal() as db:
            sess = (await db.execute(select(ChatSession).where(ChatSession.id == sess_id))).scalar_one_or_none()
            if sess is not None:
                stopped_sess_title = sess.title
                sess.mode = "agent_auto"
                sess.pending_interrupt = None
                sess.extracted_profile = latest_profile
                sess.intent_level = latest_intent
                stopped_msg = ChatMessage(
                    tenant_id=sess.tenant_id,
                    session_id=sess.id,
                    sender_type="agent",
                    sender_name="商务对话Agent",
                    content=saved_content,
                    tool_calls=completed_tools or None,
                    citations=latest_citations or None,
                    status="stopped",
                )
                db.add(stopped_msg)
                await db.commit()
        if stopped_msg is not None:
            try:
                await es_service.index_chat_message(
                    message_id=stopped_msg.id,
                    session_id=sess_id,
                    tenant_id=tenant_uuid,
                    session_title=stopped_sess_title,
                    sender_type=stopped_msg.sender_type,
                    sender_name=stopped_msg.sender_name,
                    content=stopped_msg.content,
                    status="stopped",
                    created_at=stopped_msg.created_at,
                )
            except Exception:
                pass

        try:
            await emit_dispatch_log(
                trace_id=trace_id,
                tenant_id=tenant_uuid,
                session_id=sess_id,
                source_agent="调度中枢",
                target_agent="商务对话Agent",
                event_type="StreamStoppedByUser",
                span_type="guardrail",
                step_name="用户主动中止 HITL 恢复生成",
                status="stopped",
                model_used="stream-lifecycle",
                langfuse_trace_id=lf_trace_id,
                payload={"run_id": run_id, "partial_chars": len(saved_content)},
            )
        except Exception:
            pass

        await _update_run_status(run_id, "stopped")
        await _release_active_lock(sess_id_str, run_id)
        await _append_stream_event(
            run_id,
            sess_id_str,
            {
                "type": "stopped",
                "mode": "agent_auto",
                "partial_reply": saved_content,
            },
            is_terminal=True,
        )
        raise

    except Exception as exc:
        logger.exception("Background HITL resume stream run %s failed: %s", run_id, exc)
        err_msg = str(exc) or type(exc).__name__
        err_row: ChatMessage | None = None
        err_sess_title = sess_snapshot.get("title", "")
        try:
            async with AsyncSessionLocal() as db:
                sess = (await db.execute(select(ChatSession).where(ChatSession.id == sess_id))).scalar_one_or_none()
                if sess is not None:
                    err_sess_title = sess.title
                    sess.mode = "agent_auto"
                    sess.pending_interrupt = None
                    err_row = ChatMessage(
                        tenant_id=sess.tenant_id,
                        session_id=sess.id,
                        sender_type="agent",
                        sender_name="商务对话Agent",
                        content=f"*(审批恢复生成异常中断：{err_msg})*",
                        tool_calls=completed_tools or None,
                        citations=latest_citations or None,
                        status="error",
                    )
                    db.add(err_row)
                    await db.commit()
            if err_row is not None:
                await es_service.index_chat_message(
                    message_id=err_row.id,
                    session_id=sess_id,
                    tenant_id=tenant_uuid,
                    session_title=err_sess_title,
                    sender_type=err_row.sender_type,
                    sender_name=err_row.sender_name,
                    content=err_row.content,
                    status="error",
                    created_at=err_row.created_at,
                )
        except Exception:
            pass
        await _update_run_status(run_id, "error")
        await _release_active_lock(sess_id_str, run_id)
        await _append_stream_event(
            run_id,
            sess_id_str,
            {"type": "error", "message": err_msg},
            is_terminal=True,
        )
    finally:
        _active_tasks.pop(run_id, None)
        _task_loops.pop(run_id, None)
        await _release_active_lock(sess_id_str, run_id)


async def start_customer_turn_run(
    session_id: uuid.UUID,
    user_content: str,
    *,
    is_regenerate: bool = False,
) -> dict[str, Any]:
    """获取单会话互斥锁，落库消息/清理失败占位并在后台启动独立的 Agent 流式任务."""
    run_id, _ = await _acquire_session_lock_or_raise(session_id)
    kind = "regenerate" if is_regenerate else "customer_turn"

    try:
        removed_es_ids: list[str] = []
        created_cust_msg: ChatMessage | None = None
        async with AsyncSessionLocal() as db:
            sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one()
            resolved_content = (user_content or "").strip()

            if is_regenerate:
                last_cust = (
                    await db.execute(
                        select(ChatMessage)
                        .where(ChatMessage.session_id == session_id, ChatMessage.sender_type == "customer")
                        .order_by(desc(ChatMessage.created_at))
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if last_cust is None and not resolved_content:
                    raise ValueError("当前会话暂无可重新生成的客户提问")
                if not resolved_content and last_cust is not None:
                    resolved_content = last_cust.content
                if last_cust is not None:
                    stale_rows = (
                        await db.execute(
                            select(ChatMessage.id).where(
                                ChatMessage.session_id == session_id,
                                ChatMessage.created_at >= last_cust.created_at,
                                ChatMessage.sender_type == "agent",
                                ChatMessage.status.in_(("stopped", "error")),
                            )
                        )
                    ).scalars().all()
                    removed_es_ids = [str(mid) for mid in stale_rows]
                    if stale_rows:
                        await db.execute(delete(ChatMessage).where(ChatMessage.id.in_(stale_rows)))
            else:
                created_cust_msg = ChatMessage(
                    tenant_id=sess.tenant_id,
                    session_id=sess.id,
                    sender_type="customer",
                    sender_name=sess.title.split("-")[0].strip() or "甲方代表",
                    content=resolved_content or user_content,
                    status="completed",
                )
                db.add(created_cust_msg)

            lead_memory = ""
            if sess.lead_id:
                lead = (await db.execute(select(LeadCustomer).where(LeadCustomer.id == sess.lead_id))).scalar_one_or_none()
                if lead:
                    lead_memory = lead.long_term_memory

            sess_snapshot = {
                "id": sess.id,
                "tenant_id": str(sess.tenant_id),
                "thread_id": sess.thread_id,
                "mode": sess.mode,
                "lead_id": str(sess.lead_id) if sess.lead_id else None,
                "title": sess.title,
                "extracted_profile": dict(sess.extracted_profile or {}),
                "rag_citations": list(sess.rag_citations or []),
                "intent_level": sess.intent_level or "B",
            }
            await db.commit()

        if removed_es_ids:
            try:
                await es_service.delete_chat_messages_by_ids(removed_es_ids)
            except Exception:
                pass
        if created_cust_msg is not None:
            try:
                await es_service.index_chat_message(
                    message_id=created_cust_msg.id,
                    session_id=sess_snapshot["id"],
                    tenant_id=sess_snapshot["tenant_id"],
                    session_title=sess_snapshot["title"],
                    sender_type=created_cust_msg.sender_type,
                    sender_name=created_cust_msg.sender_name,
                    content=created_cust_msg.content,
                    status="completed",
                    created_at=created_cust_msg.created_at,
                )
            except Exception:
                pass

        now_iso = _now_iso()
        meta = {
            "run_id": run_id,
            "session_id": str(session_id),
            "tenant_id": sess_snapshot["tenant_id"],
            "kind": kind,
            "status": "running",
            "started_at": now_iso,
            "updated_at": now_iso,
            "user_content": resolved_content or user_content,
        }
        await _set_run_meta(meta)
        await _append_stream_event(
            run_id,
            str(session_id),
            {"type": "ack", "session_id": str(session_id), "kind": kind},
        )

        loop = asyncio.get_running_loop()
        task = asyncio.create_task(
            _run_sales_turn_task(run_id, sess_snapshot, resolved_content or user_content, lead_memory)
        )
        _active_tasks[run_id] = task
        _task_loops[run_id] = loop
        return meta
    except Exception:
        await _release_active_lock(session_id, run_id)
        raise


async def start_hitl_resume_run(
    session_id: uuid.UUID,
    approved: bool,
    approved_rate: float | None,
    supervisor_note: str,
) -> dict[str, Any]:
    """获取单会话互斥锁并在后台启动 HITL 审批恢复流式任务."""
    run_id, _ = await _acquire_session_lock_or_raise(session_id)

    try:
        async with AsyncSessionLocal() as db:
            sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one()
            sess_snapshot = {
                "id": sess.id,
                "tenant_id": str(sess.tenant_id),
                "thread_id": sess.thread_id,
                "title": sess.title,
                "lead_id": str(sess.lead_id) if sess.lead_id else None,
                "extracted_profile": dict(sess.extracted_profile or {}),
                "rag_citations": list(sess.rag_citations or []),
                "intent_level": sess.intent_level or "S",
            }

        now_iso = _now_iso()
        meta = {
            "run_id": run_id,
            "session_id": str(session_id),
            "tenant_id": sess_snapshot["tenant_id"],
            "kind": "hitl_resume",
            "status": "running",
            "started_at": now_iso,
            "updated_at": now_iso,
            "user_content": "",
        }
        await _set_run_meta(meta)
        await _append_stream_event(
            run_id,
            str(session_id),
            {"type": "ack", "session_id": str(session_id), "kind": "hitl_resume"},
        )
        await _append_stream_event(
            run_id,
            str(session_id),
            {
                "type": "stage",
                "stage": "resuming",
                "label": "主管审批已提交，正在恢复 LangGraph 状态机并生成回复...",
            },
        )

        loop = asyncio.get_running_loop()
        task = asyncio.create_task(
            _run_hitl_resume_task(run_id, sess_snapshot, approved, approved_rate, supervisor_note)
        )
        _active_tasks[run_id] = task
        _task_loops[run_id] = loop
        return meta
    except Exception:
        await _release_active_lock(session_id, run_id)
        raise


async def stop_session_run(session_id: uuid.UUID, actor_name: str = "system") -> dict[str, Any]:
    """显式停止当前会话正在运行的后台流式任务."""
    active = await get_active_session_run(session_id)
    if active is None:
        return {"stopped": False, "run_id": None, "status": "idle"}

    run_id = active["run_id"]
    task = _active_tasks.get(run_id)
    logger.info("Actor %s explicitly stopping run %s for session %s", actor_name, run_id, session_id)
    if task is not None and not task.done():
        task.cancel()
        await asyncio.wait([task], timeout=5.0)
    else:
        await _update_run_status(run_id, "stopped")
        await _release_active_lock(session_id, run_id)

    meta = await get_run_meta(run_id)
    return {
        "stopped": True,
        "run_id": run_id,
        "status": (meta or {}).get("status", "stopped"),
    }


async def subscribe_run_events(
    run_id: str,
    after_id: str = "0-0",
    is_disconnected_cb: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """从指定 stream_id 游标起订阅 Redis Streams，断线退出绝不影响后台推理任务."""
    redis = get_async_redis()
    stream_key = _run_stream_key(run_id)
    cursor = after_id or "0-0"

    while True:
        if is_disconnected_cb is not None and await is_disconnected_cb():
            break

        entries = await redis.xread({stream_key: cursor}, count=100, block=250)
        if entries:
            for entry_id, fields in entries[0][1]:
                cursor = str(entry_id)
                raw_payload = fields.get("payload")
                if not raw_payload:
                    continue
                try:
                    ev = json.loads(raw_payload)
                except Exception:
                    continue
                ev["stream_id"] = cursor
                ev.setdefault("run_id", run_id)
                yield ev
                if ev.get("type") in ("done", "stopped", "error"):
                    return
            continue

        meta = await get_run_meta(run_id)
        if meta is None:
            yield {"type": "error", "run_id": run_id, "message": "流式任务不存在或已过期"}
            return

        if meta.get("status") in _TERMINAL_STATUSES:
            # 再做一次非阻塞尾流排空，避免状态更新与 XADD 之间的极短竞态窗口
            tail_entries = await redis.xread({stream_key: cursor}, count=200)
            if tail_entries:
                for entry_id, fields in tail_entries[0][1]:
                    cursor = str(entry_id)
                    raw_payload = fields.get("payload")
                    if not raw_payload:
                        continue
                    try:
                        ev = json.loads(raw_payload)
                    except Exception:
                        continue
                    ev["stream_id"] = cursor
                    ev.setdefault("run_id", run_id)
                    yield ev
            return
