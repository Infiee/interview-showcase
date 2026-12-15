import asyncio
import json
import uuid
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.dispatch_logger import emit_dispatch_log
from app.agents.sales_graph import (
    process_customer_turn,
    resume_pricing_approval,
)
from app.agents.stream_manager import (
    SessionBusyError,
    get_active_session_run,
    get_run_meta,
    start_customer_turn_run,
    start_hitl_resume_run,
    stop_session_run,
    subscribe_run_events,
)
from app.api.deps import CurrentActor, get_current_actor, get_tenant_db, write_audit_log
from app.models.agent import ChatMessage, ChatSession
from app.rag.es_service import es_service

router = APIRouter(prefix="/chat", tags=["智能商务对话工作台"])


def _sse_response(gen: AsyncGenerator[dict[str, Any], None], run_id: str | None = None) -> StreamingResponse:
    async def event_stream():
        try:
            async for ev in gen:
                stream_id = ev.get("stream_id")
                prefix = f"id: {stream_id}\n" if stream_id else ""
                yield f"{prefix}data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
        except asyncio.CancelledError:
            # HTTP 客户端断开或页面刷新仅结束当前订阅响应，绝不影响后台 RunManager 任务
            return
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)}, ensure_ascii=False)}\n\n"

    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    if run_id:
        headers["X-Stream-Run-Id"] = run_id

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers=headers,
    )


class CreateSessionRequest(BaseModel):
    title: str
    initial_message: str | None = None


class SendMessageRequest(BaseModel):
    content: str
    as_role: str = "customer"  # customer | human_bd


class RegenerateRequest(BaseModel):
    content: str | None = None


class ApprovalDecisionRequest(BaseModel):
    approved: bool
    approved_rate: float | None = None
    supervisor_note: str = ""


class ModeToggleRequest(BaseModel):
    mode: str  # agent_auto | human_takeover


@router.get("/sessions")
async def list_sessions(
    db: AsyncSession = Depends(get_tenant_db),
):
    rows = (
        await db.execute(select(ChatSession).order_by(desc(ChatSession.updated_at)))
    ).scalars().all()
    results = []
    for s in rows:
        active_run = await get_active_session_run(s.id)
        results.append(
            {
                "id": str(s.id),
                "tenant_id": str(s.tenant_id),
                "lead_id": str(s.lead_id) if s.lead_id else None,
                "thread_id": s.thread_id,
                "title": s.title,
                "mode": s.mode,
                "intent_level": s.intent_level,
                "extracted_profile": s.extracted_profile,
                "rag_citations": s.rag_citations,
                "pending_interrupt": s.pending_interrupt,
                "has_active_run": bool(active_run),
                "updated_at": s.updated_at.isoformat(),
            }
        )
    return results


@router.get("/messages/search")
async def search_chat_messages_endpoint(
    q: str = "",
    limit: int = 30,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    """基于 Elasticsearch 的多租户历史聊天全文高亮检索（ES 离线时自动回退至 PG18 RLS ILIKE 查询）."""
    clean_q = (q or "").strip()
    if not clean_q:
        es_ok = await es_service.ping()
        await db.commit()
        return {
            "query": q,
            "engine": "elasticsearch" if es_ok else "postgres_fallback",
            "took_ms": 0,
            "total": 0,
            "hits": [],
            "sender_buckets": [],
        }

    es_res = await es_service.search_chat_messages(
        clean_q,
        tenant_id=actor.tenant_id,
        is_internal=actor.is_internal,
        limit=limit,
    )
    if es_res.get("online"):
        await db.commit()
        return {
            "query": clean_q,
            "engine": "elasticsearch",
            "took_ms": es_res["took_ms"],
            "total": es_res["total"],
            "hits": es_res["hits"],
            "sender_buckets": es_res["sender_buckets"],
        }

    # ES 离线时优雅降级为受 PG18 RLS 保护的数据库查询
    rows = (
        await db.execute(
            select(ChatMessage, ChatSession.title)
            .join(ChatSession, ChatSession.id == ChatMessage.session_id)
            .where(ChatMessage.content.ilike(f"%{clean_q}%"))
            .order_by(desc(ChatMessage.created_at))
            .limit(max(1, min(50, int(limit))))
        )
    ).all()
    await db.commit()
    hits = [
        {
            "message_id": str(msg.id),
            "session_id": str(msg.session_id),
            "tenant_id": str(msg.tenant_id),
            "session_title": sess_title or "",
            "sender_type": msg.sender_type,
            "sender_name": msg.sender_name,
            "status": getattr(msg, "status", "completed"),
            "score": 1.0,
            "highlight": (msg.content or "")[:160],
            "highlights": [(msg.content or "")[:160]],
            "content": msg.content,
            "created_at": msg.created_at.isoformat() if msg.created_at else "",
        }
        for msg, sess_title in rows
    ]
    return {
        "query": clean_q,
        "engine": "postgres_fallback",
        "took_ms": 0,
        "total": len(hits),
        "hits": hits,
        "sender_buckets": [],
    }


@router.post("/sessions")
async def create_session(
    payload: CreateSessionRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    sess = ChatSession(
        tenant_id=actor.tenant_id,
        thread_id=f"thread_{uuid.uuid4().hex[:12]}",
        title=payload.title,
        mode="agent_auto",
        intent_level="B",
        extracted_profile={},
        rag_citations=[],
    )
    db.add(sess)
    await db.flush()
    session_id = sess.id
    await db.commit()

    outcome = None
    if payload.initial_message:
        outcome = await process_customer_turn(sess, payload.initial_message)

    return {"id": str(session_id), "thread_id": sess.thread_id, "outcome": outcome}


@router.get("/sessions/{session_id}/messages")
async def get_session_messages(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
):
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在或无权访问")

    active_run = await get_active_session_run(sess.id)
    msgs = (
        await db.execute(
            select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at)
        )
    ).scalars().all()
    return {
        "session": {
            "id": str(sess.id),
            "title": sess.title,
            "mode": sess.mode,
            "intent_level": sess.intent_level,
            "extracted_profile": sess.extracted_profile,
            "rag_citations": sess.rag_citations,
            "pending_interrupt": sess.pending_interrupt,
            "lead_id": str(sess.lead_id) if sess.lead_id else None,
            "active_run": active_run,
        },
        "messages": [
            {
                "id": str(m.id),
                "sender_type": m.sender_type,
                "sender_name": m.sender_name,
                "content": m.content,
                "tool_calls": m.tool_calls,
                "citations": m.citations,
                "status": getattr(m, "status", "completed"),
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
    }


@router.post("/sessions/{session_id}/messages")
async def send_session_message(
    session_id: uuid.UUID,
    payload: SendMessageRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在")

    if payload.as_role == "human_bd":
        if not actor.is_internal:
            raise HTTPException(status_code=403, detail="仅内部商务或超管可执行人工回复")
        await stop_session_run(session_id, actor.name)
        sess.mode = "human_takeover"
        bd_msg = ChatMessage(
            tenant_id=sess.tenant_id,
            session_id=sess.id,
            sender_type="human_bd",
            sender_name=f"{actor.name} (人工接管)",
            content=payload.content,
            status="completed",
        )
        db.add(bd_msg)
        await write_audit_log(db, actor, "HUMAN_BD_REPLY", "chat_session", str(sess.id), {"content": payload.content[:100]})
        await db.commit()
        try:
            await es_service.index_chat_message(
                message_id=bd_msg.id,
                session_id=sess.id,
                tenant_id=sess.tenant_id,
                session_title=sess.title,
                sender_type=bd_msg.sender_type,
                sender_name=bd_msg.sender_name,
                content=bd_msg.content,
                status="completed",
                created_at=bd_msg.created_at,
            )
        except Exception:
            pass
        await emit_dispatch_log(
            trace_id=f"tr_bd_{uuid.uuid4().hex[:8]}",
            tenant_id=sess.tenant_id,
            session_id=sess.id,
            source_agent="内部真人商务",
            target_agent="甲方客户",
            event_type="HumanTakeoverReply",
            status="success",
            model_used="human-bd",
            payload={"actor": actor.name},
        )
        return {"mode": sess.mode, "assistant_reply": None}

    active_run = await get_active_session_run(session_id)
    if active_run:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "当前会话正在生成回复中，请稍候或先停止生成",
                "active_run_id": active_run["run_id"],
            },
        )

    await db.commit()
    return await process_customer_turn(sess, payload.content)


@router.post("/sessions/{session_id}/messages/stream")
async def stream_session_message(
    session_id: uuid.UUID,
    payload: SendMessageRequest,
    request: Request,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在")

    if payload.as_role == "human_bd":
        if not actor.is_internal:
            raise HTTPException(status_code=403, detail="仅内部商务或超管可执行人工回复")
        await stop_session_run(session_id, actor.name)
        sess.mode = "human_takeover"
        sess_tenant = sess.tenant_id
        sess_uuid = sess.id
        sess_title = sess.title
        bd_msg = ChatMessage(
            tenant_id=sess_tenant,
            session_id=sess_uuid,
            sender_type="human_bd",
            sender_name=f"{actor.name} (人工接管)",
            content=payload.content,
            status="completed",
        )
        db.add(bd_msg)
        await write_audit_log(db, actor, "HUMAN_BD_REPLY", "chat_session", str(sess_uuid), {"content": payload.content[:100]})
        await db.commit()
        try:
            await es_service.index_chat_message(
                message_id=bd_msg.id,
                session_id=sess_uuid,
                tenant_id=sess_tenant,
                session_title=sess_title,
                sender_type=bd_msg.sender_type,
                sender_name=bd_msg.sender_name,
                content=bd_msg.content,
                status="completed",
                created_at=bd_msg.created_at,
            )
        except Exception:
            pass
        await emit_dispatch_log(
            trace_id=f"tr_bd_{uuid.uuid4().hex[:8]}",
            tenant_id=sess_tenant,
            session_id=sess_uuid,
            source_agent="内部真人商务",
            target_agent="甲方客户",
            event_type="HumanTakeoverReply",
            status="success",
            model_used="human-bd",
            payload={"actor": actor.name},
        )

        async def _single_done():
            yield {"type": "done", "mode": "human_takeover", "pending_interrupt": None, "assistant_reply": None}

        return _sse_response(_single_done())

    await db.commit()
    try:
        run_meta = await start_customer_turn_run(session_id, payload.content)
    except SessionBusyError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "当前会话正在生成回复中，请稍候或先停止生成",
                "active_run_id": exc.active_run_id,
            },
        ) from exc

    return _sse_response(
        subscribe_run_events(
            run_meta["run_id"],
            after_id="0-0",
            is_disconnected_cb=request.is_disconnected,
        ),
        run_id=run_meta["run_id"],
    )


@router.get("/sessions/{session_id}/runs/{run_id}/stream")
async def reconnect_session_run_stream(
    session_id: uuid.UUID,
    run_id: str,
    request: Request,
    after_id: str | None = None,
    db: AsyncSession = Depends(get_tenant_db),
):
    """断线重连 / 页面刷新后按 Redis Stream 游标自动恢复事件回放与实时续流."""
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在或无权访问")

    meta = await get_run_meta(run_id)
    if meta is None or meta.get("session_id") != str(session_id):
        raise HTTPException(status_code=404, detail="流式运行实例不存在或已过期")

    await db.commit()
    effective_after_id = after_id or request.headers.get("Last-Event-ID") or "0-0"
    return _sse_response(
        subscribe_run_events(
            run_id,
            after_id=effective_after_id,
            is_disconnected_cb=request.is_disconnected,
        ),
        run_id=run_id,
    )


@router.post("/sessions/{session_id}/stop")
async def stop_chat_session_stream(
    session_id: uuid.UUID,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    """显式中止当前会话正在运行的后台生成任务，保存半截回复并清理悬空工具状态."""
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在")

    res = await stop_session_run(session_id, actor.name)
    if res.get("stopped"):
        await write_audit_log(
            db,
            actor,
            "STOP_CHAT_STREAM",
            "chat_session",
            str(sess.id),
            {"run_id": res.get("run_id"), "status": res.get("status")},
        )
    await db.commit()
    return res


@router.post("/sessions/{session_id}/regenerate/stream")
async def regenerate_session_message_stream(
    session_id: uuid.UUID,
    request: Request,
    payload: RegenerateRequest | None = Body(default=None),
    db: AsyncSession = Depends(get_tenant_db),
):
    """针对中止/失败/孤立的最近一轮客户提问一键重新生成（支持断线续流）."""
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在")
    if sess.mode == "pending_approval":
        raise HTTPException(status_code=400, detail="当前会话处于特批挂起状态，请先完成审批或切换模式")

    resolved_content = (payload.content if payload and payload.content else "").strip()
    if not resolved_content:
        last_cust = (
            await db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.sender_type == "customer")
                .order_by(desc(ChatMessage.created_at))
                .limit(1)
            )
        ).scalar_one_or_none()
        if last_cust is None:
            raise HTTPException(status_code=400, detail="当前会话暂无可重新生成的客户提问")
        resolved_content = last_cust.content

    await db.commit()
    try:
        run_meta = await start_customer_turn_run(session_id, resolved_content, is_regenerate=True)
    except SessionBusyError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "当前会话正在生成回复中，请稍候或先停止生成",
                "active_run_id": exc.active_run_id,
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return _sse_response(
        subscribe_run_events(
            run_meta["run_id"],
            after_id="0-0",
            is_disconnected_cb=request.is_disconnected,
        ),
        run_id=run_meta["run_id"],
    )


@router.post("/sessions/{session_id}/approve")
async def approve_interrupted_quote(
    session_id: uuid.UUID,
    payload: ApprovalDecisionRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部商务或管理员有权审批特批报价")
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在")
    if sess.mode != "pending_approval":
        raise HTTPException(status_code=400, detail="当前会话未处于特批挂起状态")
    active_run = await get_active_session_run(session_id)
    if active_run:
        raise HTTPException(
            status_code=409,
            detail={"message": "当前会话正在生成回复中，请稍候", "active_run_id": active_run["run_id"]},
        )

    await write_audit_log(
        db,
        actor,
        "APPROVE_PRICING_INTERRUPT" if payload.approved else "REJECT_PRICING_INTERRUPT",
        "chat_session",
        str(sess.id),
        payload.model_dump(),
    )
    await db.commit()
    return await resume_pricing_approval(
        sess,
        approved=payload.approved,
        approved_rate=payload.approved_rate,
        supervisor_note=payload.supervisor_note,
    )


@router.post("/sessions/{session_id}/approve/stream")
async def stream_approve_interrupted_quote(
    session_id: uuid.UUID,
    payload: ApprovalDecisionRequest,
    request: Request,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部商务或管理员有权审批特批报价")
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在")
    if sess.mode != "pending_approval":
        raise HTTPException(status_code=400, detail="当前会话未处于特批挂起状态")

    await write_audit_log(
        db,
        actor,
        "APPROVE_PRICING_INTERRUPT" if payload.approved else "REJECT_PRICING_INTERRUPT",
        "chat_session",
        str(sess.id),
        payload.model_dump(),
    )
    await db.commit()

    try:
        run_meta = await start_hitl_resume_run(
            session_id,
            approved=payload.approved,
            approved_rate=payload.approved_rate,
            supervisor_note=payload.supervisor_note,
        )
    except SessionBusyError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "当前会话正在生成回复中，请稍候或先停止生成",
                "active_run_id": exc.active_run_id,
            },
        ) from exc

    return _sse_response(
        subscribe_run_events(
            run_meta["run_id"],
            after_id="0-0",
            is_disconnected_cb=request.is_disconnected,
        ),
        run_id=run_meta["run_id"],
    )


@router.post("/sessions/{session_id}/mode")
async def toggle_session_mode(
    session_id: uuid.UUID,
    payload: ModeToggleRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="无权限切换人工接管模式")
    if payload.mode not in ("agent_auto", "human_takeover"):
        raise HTTPException(status_code=400, detail="模式仅支持 agent_auto 或 human_takeover")
    sess = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="会话不存在")
    if payload.mode == "human_takeover":
        await stop_session_run(session_id, actor.name)
    sess.mode = payload.mode
    if payload.mode == "agent_auto":
        sess.pending_interrupt = None
    sys_msg = ChatMessage(
        tenant_id=sess.tenant_id,
        session_id=sess.id,
        sender_type="system",
        sender_name="调度中枢",
        content="已切换为【真人商务接管】模式，AI 自动回复已暂停。"
        if payload.mode == "human_takeover"
        else "已交还【商务对话 Agent】自动托管。",
        status="completed",
    )
    db.add(sys_msg)
    await db.commit()
    try:
        await es_service.index_chat_message(
            message_id=sys_msg.id,
            session_id=sess.id,
            tenant_id=sess.tenant_id,
            session_title=sess.title,
            sender_type=sys_msg.sender_type,
            sender_name=sys_msg.sender_name,
            content=sys_msg.content,
            status="completed",
            created_at=sys_msg.created_at,
        )
    except Exception:
        pass
    return {"mode": sess.mode}
