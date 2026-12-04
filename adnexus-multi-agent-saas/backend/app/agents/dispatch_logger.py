import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.core.database import AsyncSessionLocal, SyncSessionLocal
from app.core.redis_client import publish_orchestrator_event, publish_orchestrator_event_sync
from app.models.agent import AgentDispatchLog


def _serialize_event(row: AgentDispatchLog) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "trace_id": row.trace_id,
        "tenant_id": str(row.tenant_id),
        "session_id": str(row.session_id) if row.session_id else None,
        "source_agent": row.source_agent,
        "target_agent": row.target_agent,
        "event_type": row.event_type,
        "span_type": row.span_type,
        "step_name": row.step_name or row.event_type,
        "status": row.status,
        "model_used": row.model_used,
        "fallback_used": row.fallback_used,
        "latency_ms": row.latency_ms,
        "langfuse_trace_id": row.langfuse_trace_id,
        "prompt_tokens": row.prompt_tokens,
        "completion_tokens": row.completion_tokens,
        "total_tokens": row.total_tokens,
        "estimated_cost_rmb": float(row.estimated_cost_rmb or 0),
        "payload": row.payload,
        "input_payload": row.input_payload,
        "output_payload": row.output_payload,
        "error_detail": row.error_detail,
        "created_at": row.created_at.isoformat() if row.created_at else datetime.now(UTC).isoformat(),
    }


async def emit_dispatch_log(
    *,
    trace_id: str,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID | None = None,
    source_agent: str,
    target_agent: str,
    event_type: str,
    span_type: str = "agent",
    step_name: str = "",
    status: str = "success",
    model_used: str = "rule-engine",
    fallback_used: bool = False,
    latency_ms: int = 0,
    langfuse_trace_id: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    estimated_cost_rmb: float = 0.0,
    payload: dict[str, Any] | None = None,
    input_payload: dict[str, Any] | None = None,
    output_payload: dict[str, Any] | None = None,
    error_detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """写入 AgentDispatchLog 并通过 Redis PubSub 实时推送给调度中枢前端."""
    data = payload or {}
    async with AsyncSessionLocal() as db:
        row = AgentDispatchLog(
            trace_id=trace_id,
            tenant_id=tenant_id,
            session_id=session_id,
            source_agent=source_agent,
            target_agent=target_agent,
            event_type=event_type,
            span_type=span_type,
            step_name=step_name or event_type,
            status=status,
            model_used=model_used,
            fallback_used=fallback_used,
            latency_ms=latency_ms,
            langfuse_trace_id=langfuse_trace_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens or (prompt_tokens + completion_tokens),
            estimated_cost_rmb=Decimal(str(round(float(estimated_cost_rmb or 0.0), 6))),
            payload=data,
            input_payload=input_payload,
            output_payload=output_payload,
            error_detail=error_detail,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        event = _serialize_event(row)
    await publish_orchestrator_event(event)
    return event


def emit_dispatch_log_sync(
    *,
    trace_id: str,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID | None = None,
    source_agent: str,
    target_agent: str,
    event_type: str,
    span_type: str = "agent",
    step_name: str = "",
    status: str = "success",
    model_used: str = "rule-engine",
    fallback_used: bool = False,
    latency_ms: int = 0,
    langfuse_trace_id: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    estimated_cost_rmb: float = 0.0,
    payload: dict[str, Any] | None = None,
    input_payload: dict[str, Any] | None = None,
    output_payload: dict[str, Any] | None = None,
    error_detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = payload or {}
    with SyncSessionLocal() as db:
        row = AgentDispatchLog(
            trace_id=trace_id,
            tenant_id=tenant_id,
            session_id=session_id,
            source_agent=source_agent,
            target_agent=target_agent,
            event_type=event_type,
            span_type=span_type,
            step_name=step_name or event_type,
            status=status,
            model_used=model_used,
            fallback_used=fallback_used,
            latency_ms=latency_ms,
            langfuse_trace_id=langfuse_trace_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens or (prompt_tokens + completion_tokens),
            estimated_cost_rmb=Decimal(str(round(float(estimated_cost_rmb or 0.0), 6))),
            payload=data,
            input_payload=input_payload,
            output_payload=output_payload,
            error_detail=error_detail,
        )
        db.add(row)
        db.commit()
        await_event = _serialize_event(row)
    publish_orchestrator_event_sync(await_event)
    return await_event
