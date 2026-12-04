import asyncio
import logging
import uuid
from collections.abc import AsyncGenerator
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

_langfuse_client: Any = None
_langfuse_init_failed = False


def get_langfuse_client() -> Any:
    """惰性初始化 Langfuse v3+ OpenTelemetry 客户端（网络异常时安全降级）."""
    global _langfuse_client, _langfuse_init_failed
    if not settings.LANGFUSE_ENABLED or not settings.LANGFUSE_PUBLIC_KEY or not settings.LANGFUSE_SECRET_KEY:
        return None
    if _langfuse_client is not None:
        return _langfuse_client
    if _langfuse_init_failed:
        return None
    try:
        from langfuse import Langfuse

        _langfuse_client = Langfuse(
            public_key=settings.LANGFUSE_PUBLIC_KEY,
            secret_key=settings.LANGFUSE_SECRET_KEY,
            host=settings.LANGFUSE_BASE_URL,
        )
        return _langfuse_client
    except Exception as exc:
        logger.warning("Langfuse client init skipped/degraded: %s", exc)
        _langfuse_init_failed = True
        return None


def make_langfuse_trace_id() -> str:
    return uuid.uuid4().hex


def build_langfuse_trace_url(lf_trace_id: str | None) -> str | None:
    if not lf_trace_id or not settings.LANGFUSE_ENABLED:
        return None
    base = settings.LANGFUSE_PUBLIC_BASE_URL.rstrip("/")
    return f"{base}/project/{settings.LANGFUSE_PROJECT_ID}/traces/{lf_trace_id}"


def create_langfuse_callback_handler(trace_id: str | None = None) -> Any:
    client = get_langfuse_client()
    if client is None:
        return None
    try:
        from langfuse.langchain import CallbackHandler

        if trace_id:
            return CallbackHandler(trace_context={"trace_id": trace_id})
        return CallbackHandler()
    except Exception as exc:
        logger.debug("Langfuse CallbackHandler unavailable: %s", exc)
        return None


@dataclass
class LangfuseTraceSession:
    trace_id: str
    span: Any = None
    callback_handler: Any = None

    def update(
        self,
        *,
        output: Any = None,
        level: str | None = None,
        status_message: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self.span is None:
            return
        try:
            kwargs: dict[str, Any] = {}
            if output is not None:
                kwargs["output"] = output
            if level is not None:
                kwargs["level"] = level
            if status_message is not None:
                kwargs["status_message"] = status_message
            if metadata is not None:
                kwargs["metadata"] = metadata
            if kwargs:
                self.span.update(**kwargs)
        except Exception as exc:
            logger.debug("Langfuse span update failed: %s", exc)


@asynccontextmanager
async def langfuse_trace_context(
    *,
    name: str,
    trace_id: str | None = None,
    as_type: str = "agent",
    user_id: str | None = None,
    session_id: str | None = None,
    tags: list[str] | None = None,
    input_data: Any = None,
    metadata: dict[str, Any] | None = None,
) -> AsyncGenerator[LangfuseTraceSession, None]:
    """为 LangGraph / RAG / Fault Drill 请求创建统一父级 OpenTelemetry Trace 上下文."""
    lf_trace_id = trace_id or make_langfuse_trace_id()
    client = get_langfuse_client()
    if client is None:
        yield LangfuseTraceSession(trace_id=lf_trace_id)
        return

    stack = ExitStack()
    span = None
    cb = None
    try:
        try:
            from langfuse import propagate_attributes

            attr_kwargs: dict[str, Any] = {"trace_name": name}
            if user_id:
                attr_kwargs["user_id"] = user_id
            if session_id:
                attr_kwargs["session_id"] = session_id
            if tags:
                attr_kwargs["tags"] = tags
            if metadata:
                attr_kwargs["metadata"] = {k: str(v) for k, v in metadata.items()}
            stack.enter_context(propagate_attributes(**attr_kwargs))
        except Exception as exc:
            logger.debug("propagate_attributes fallback: %s", exc)

        try:
            span = stack.enter_context(
                client.start_as_current_observation(
                    trace_context={"trace_id": lf_trace_id},
                    name=name,
                    as_type=as_type,
                    input=input_data,
                    metadata=metadata,
                )
            )
            cb = create_langfuse_callback_handler()
        except Exception as exc:
            logger.debug("Langfuse root observation degraded: %s", exc)
            span = None
            cb = None

        ctx = LangfuseTraceSession(trace_id=lf_trace_id, span=span, callback_handler=cb)
        try:
            yield ctx
        except Exception as exc:
            ctx.update(level="ERROR", status_message=str(exc), output={"error": str(exc)})
            raise
    finally:
        stack.close()


def emit_child_observation(
    *,
    name: str,
    as_type: str = "span",
    trace_id: str | None = None,
    input_data: Any = None,
    output_data: Any = None,
    model: str | None = None,
    usage_details: dict[str, int] | None = None,
    cost_details: dict[str, float] | None = None,
    level: str | None = None,
    status_message: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """在当前或指定 trace_id 下记录一条带 Token/Cost/Error 的子 Observation."""
    client = get_langfuse_client()
    if client is None:
        return
    try:
        kwargs: dict[str, Any] = {
            "name": name,
            "as_type": as_type,
            "input": input_data,
            "output": output_data,
            "metadata": metadata,
        }
        if trace_id:
            kwargs["trace_context"] = {"trace_id": trace_id}
        if model:
            kwargs["model"] = model
        if usage_details:
            kwargs["usage_details"] = usage_details
        if cost_details:
            kwargs["cost_details"] = cost_details
        if level:
            kwargs["level"] = level
        if status_message:
            kwargs["status_message"] = status_message
        with client.start_as_current_observation(**kwargs):
            pass
    except Exception as exc:
        logger.debug("Langfuse child observation skipped: %s", exc)


async def flush_langfuse_async() -> None:
    client = get_langfuse_client()
    if client is None:
        return
    try:
        await asyncio.to_thread(client.flush)
    except Exception as exc:
        logger.debug("Langfuse flush skipped: %s", exc)


def shutdown_langfuse() -> None:
    global _langfuse_client
    if _langfuse_client is not None:
        try:
            _langfuse_client.flush()
            _langfuse_client.shutdown()
        except Exception:
            pass
        _langfuse_client = None
