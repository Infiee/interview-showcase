import json
import uuid
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.dispatch_logger import emit_dispatch_log
from app.agents.sales_graph import (
    process_customer_turn,
    resume_pricing_approval,
    stream_customer_turn,
    stream_resume_pricing_approval,
)
from app.api.deps import CurrentActor, get_current_actor, get_tenant_db, write_audit_log
from app.models.agent import ChatMessage, ChatSession

router = APIRouter(prefix="/chat", tags=["智能商务对话工作台"])


def _sse_response(gen: AsyncGenerator[dict[str, Any], None]) -> StreamingResponse:
    async def event_stream():
        try:
            async for ev in gen:
                yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class CreateSessionRequest(BaseModel):
    title: str
    initial_message: str | None = None


class SendMessageRequest(BaseModel):
    content: str
    as_role: str = "customer"  # customer | human_bd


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
    return [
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
            "updated_at": s.updated_at.isoformat(),
        }
        for s in rows
    ]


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
        },
        "messages": [
            {
                "id": str(m.id),
                "sender_type": m.sender_type,
                "sender_name": m.sender_name,
                "content": m.content,
                "tool_calls": m.tool_calls,
                "citations": m.citations,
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
        sess.mode = "human_takeover"
        db.add(
            ChatMessage(
                tenant_id=sess.tenant_id,
                session_id=sess.id,
                sender_type="human_bd",
                sender_name=f"{actor.name} (人工接管)",
                content=payload.content,
            )
        )
        await write_audit_log(db, actor, "HUMAN_BD_REPLY", "chat_session", str(sess.id), {"content": payload.content[:100]})
        await db.commit()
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

    await db.commit()
    return await process_customer_turn(sess, payload.content)


@router.post("/sessions/{session_id}/messages/stream")
async def stream_session_message(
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
        sess.mode = "human_takeover"
        sess_tenant = sess.tenant_id
        sess_uuid = sess.id
        db.add(
            ChatMessage(
                tenant_id=sess_tenant,
                session_id=sess_uuid,
                sender_type="human_bd",
                sender_name=f"{actor.name} (人工接管)",
                content=payload.content,
            )
        )
        await write_audit_log(db, actor, "HUMAN_BD_REPLY", "chat_session", str(sess_uuid), {"content": payload.content[:100]})
        await db.commit()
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
    return _sse_response(stream_customer_turn(session_id, payload.content))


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
    return _sse_response(
        stream_resume_pricing_approval(
            session_id,
            approved=payload.approved,
            approved_rate=payload.approved_rate,
            supervisor_note=payload.supervisor_note,
        )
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
    sess.mode = payload.mode
    if payload.mode == "agent_auto":
        sess.pending_interrupt = None
    db.add(
        ChatMessage(
            tenant_id=sess.tenant_id,
            session_id=sess.id,
            sender_type="system",
            sender_name="调度中枢",
            content="已切换为【真人商务接管】模式，AI 自动回复已暂停。"
            if payload.mode == "human_takeover"
            else "已交还【商务对话 Agent】自动托管。",
        )
    )
    await db.commit()
    return {"mode": sess.mode}
