import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from langchain_core.messages import message_chunk_to_message
from langchain_openai import ChatOpenAI

logger = logging.getLogger(__name__)

_BALANCE_CACHE_TTL_SEC = 60.0
_balance_cache: dict[str, tuple[float, dict[str, Any]]] = {}


@dataclass
class LLMCallMeta:
    model_used: str
    fallback_used: bool
    live_llm: bool
    error_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    estimated_cost_rmb: float = 0.0


def _extract_usage(
    ai_msg: Any,
    fallback_model: str,
) -> tuple[int, int, int, int, str]:
    usage = getattr(ai_msg, "usage_metadata", None) or {}
    resp_meta = getattr(ai_msg, "response_metadata", None) or {}
    token_usage = resp_meta.get("token_usage") or {}

    input_details = usage.get("input_token_details") or {}
    prompt_details = token_usage.get("prompt_tokens_details") or {}
    cached_tok = int(
        input_details.get("cache_read")
        or token_usage.get("prompt_cache_hit_tokens")
        or prompt_details.get("cached_tokens")
        or 0
    )

    p_tok = int(token_usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    c_tok = int(token_usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    t_tok = int(token_usage.get("total_tokens") or usage.get("total_tokens") or 0)

    if t_tok > 0 and p_tok > 0 and p_tok + c_tok < t_tok and p_tok + cached_tok + c_tok == t_tok:
        p_tok = p_tok + cached_tok

    if t_tok == 0 and (p_tok > 0 or c_tok > 0):
        t_tok = p_tok + c_tok

    actual_model = str(resp_meta.get("model_name") or "").strip() or fallback_model
    return p_tok, c_tok, t_tok, cached_tok, actual_model


async def fetch_official_provider_balance(runtime_cfg: dict[str, Any]) -> dict[str, Any]:
    """查询官方渠道账户实时余额（当前仅接入 DeepSeek /user/balance，带 60s 内存缓存，绝不估算）."""
    primary_url = (runtime_cfg.get("llm_primary_base_url") or "").strip()
    primary_key = (runtime_cfg.get("llm_primary_api_key") or "").strip()
    primary_model = (runtime_cfg.get("llm_primary_model") or "").strip()

    if "api.deepseek.com" in primary_url and primary_key:
        cache_key = f"deepseek:{primary_key[:8]}:{primary_key[-4:]}"
        cached = _balance_cache.get(cache_key)
        now = time.monotonic()
        if cached and (now - cached[0]) < _BALANCE_CACHE_TTL_SEC:
            return {**cached[1], "model": primary_model}

        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(
                    "https://api.deepseek.com/user/balance",
                    headers={"Authorization": f"Bearer {primary_key}"},
                )
            if resp.status_code == 200:
                body = resp.json()
                infos = body.get("balance_infos") or []
                info = next((item for item in infos if item.get("currency") == "CNY"), infos[0] if infos else {})
                currency = str(info.get("currency") or "CNY")
                res = {
                    "supported": True,
                    "provider": "DeepSeek 官方 API",
                    "model": primary_model,
                    "is_available": bool(body.get("is_available", True)),
                    "currency": currency,
                    "currency_symbol": "¥" if currency == "CNY" else "$",
                    "total_balance": str(info.get("total_balance", "0.00")),
                    "topped_up_balance": str(info.get("topped_up_balance", "0.00")),
                    "granted_balance": str(info.get("granted_balance", "0.00")),
                }
                _balance_cache[cache_key] = (now, res)
                return res
        except Exception as exc:
            logger.debug("Fetch DeepSeek official balance failed: %s", exc)

    return {
        "supported": False,
        "provider": primary_url or "未配置",
        "model": primary_model,
    }


def build_chat_model(
    base_url: str,
    api_key: str,
    model_name: str,
    temperature: float = 0.2,
    timeout: float = 25.0,
    streaming: bool = False,
) -> ChatOpenAI:
    kwargs: dict[str, Any] = {
        "base_url": base_url,
        "api_key": api_key,
        "model": model_name,
        "temperature": temperature,
        "timeout": timeout,
        "max_retries": 1,
        "streaming": streaming,
    }
    if streaming:
        kwargs["stream_usage"] = True
    return ChatOpenAI(**kwargs)


def _build_run_config(
    callbacks: list[Any] | None,
    metadata: dict[str, Any] | None,
) -> dict[str, Any] | None:
    cfg: dict[str, Any] = {}
    if callbacks:
        cfg["callbacks"] = callbacks
    if metadata:
        cfg["metadata"] = metadata
    return cfg or None


async def invoke_with_failover(
    runtime_cfg: dict[str, Any],
    messages: list[Any],
    tools: list[Any] | None = None,
    callbacks: list[Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> tuple[Any, LLMCallMeta]:
    """主备大模型自动容灾降级网关：主模型异常/限流/超时自动切换至备用通道并采集 Token/成本."""
    primary_key = (runtime_cfg.get("llm_primary_api_key") or "").strip()
    fallback_key = (runtime_cfg.get("llm_fallback_api_key") or "").strip()
    primary_model = runtime_cfg.get("llm_primary_model", "deepseek-chat")
    fallback_model = runtime_cfg.get("llm_fallback_model", "qwen-plus")
    run_cfg = _build_run_config(callbacks, metadata)

    last_err: str | None = None

    if primary_key:
        try:
            llm = build_chat_model(
                runtime_cfg["llm_primary_base_url"],
                primary_key,
                primary_model,
            )
            runnable = llm.bind_tools(tools) if tools else llm
            res = await runnable.ainvoke(messages, config=run_cfg)
            p_t, c_t, t_t, cached_t, used_model = _extract_usage(res, primary_model)
            return res, LLMCallMeta(
                model_used=used_model,
                fallback_used=False,
                live_llm=True,
                prompt_tokens=p_t,
                completion_tokens=c_t,
                total_tokens=t_t,
                cached_tokens=cached_t,
            )
        except Exception as exc:
            last_err = str(exc)
            logger.warning("Primary LLM (%s) failed, failing over: %s", primary_model, exc)

    if fallback_key:
        try:
            llm = build_chat_model(
                runtime_cfg["llm_fallback_base_url"],
                fallback_key,
                fallback_model,
            )
            runnable = llm.bind_tools(tools) if tools else llm
            res = await runnable.ainvoke(messages, config=run_cfg)
            p_t, c_t, t_t, cached_t, used_model = _extract_usage(res, fallback_model)
            return res, LLMCallMeta(
                model_used=used_model,
                fallback_used=bool(primary_key),
                live_llm=True,
                error_reason=last_err,
                prompt_tokens=p_t,
                completion_tokens=c_t,
                total_tokens=t_t,
                cached_tokens=cached_t,
            )
        except Exception as exc:
            last_err = str(exc)
            logger.error("Fallback LLM (%s) also failed: %s", fallback_model, exc)

    return None, LLMCallMeta(
        model_used="deterministic-fallback-engine",
        fallback_used=bool(primary_key or fallback_key),
        live_llm=False,
        error_reason=last_err or "未配置大模型 API Key，启用确定性规则兜底引擎",
    )


async def _run_stream_once(
    base_url: str,
    api_key: str,
    model_name: str,
    messages: list[Any],
    tools: list[Any] | None,
    on_token: Callable[[str], None] | None,
    run_cfg: dict[str, Any] | None,
) -> Any:
    llm = build_chat_model(
        base_url,
        api_key,
        model_name,
        timeout=45.0,
        streaming=True,
    )
    runnable = llm.bind_tools(tools) if tools else llm
    acc = None
    async for chunk in runnable.astream(messages, config=run_cfg):
        acc = chunk if acc is None else acc + chunk
        content = getattr(chunk, "content", None)
        if isinstance(content, str) and content and on_token is not None:
            on_token(content)
    if acc is None:
        raise RuntimeError(f"Empty stream returned from {model_name}")
    return message_chunk_to_message(acc)


async def stream_with_failover(
    runtime_cfg: dict[str, Any],
    messages: list[Any],
    tools: list[Any] | None = None,
    on_token: Callable[[str], None] | None = None,
    on_reset: Callable[[], None] | None = None,
    callbacks: list[Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> tuple[Any, LLMCallMeta]:
    """流式主备大模型容灾降级网关：实时输出 token、采集 stream_usage 与自动 Failover."""
    primary_key = (runtime_cfg.get("llm_primary_api_key") or "").strip()
    fallback_key = (runtime_cfg.get("llm_fallback_api_key") or "").strip()
    primary_model = runtime_cfg.get("llm_primary_model", "deepseek-chat")
    fallback_model = runtime_cfg.get("llm_fallback_model", "qwen-plus")
    run_cfg = _build_run_config(callbacks, metadata)

    last_err: str | None = None

    if primary_key:
        try:
            res = await _run_stream_once(
                runtime_cfg["llm_primary_base_url"],
                primary_key,
                primary_model,
                messages,
                tools,
                on_token,
                run_cfg,
            )
            p_t, c_t, t_t, cached_t, used_model = _extract_usage(res, primary_model)
            return res, LLMCallMeta(
                model_used=used_model,
                fallback_used=False,
                live_llm=True,
                prompt_tokens=p_t,
                completion_tokens=c_t,
                total_tokens=t_t,
                cached_tokens=cached_t,
            )
        except Exception as exc:
            last_err = str(exc)
            logger.warning("Primary streaming LLM (%s) failed, failing over: %s", primary_model, exc)
            if on_reset is not None:
                on_reset()

    if fallback_key:
        try:
            res = await _run_stream_once(
                runtime_cfg["llm_fallback_base_url"],
                fallback_key,
                fallback_model,
                messages,
                tools,
                on_token,
                run_cfg,
            )
            p_t, c_t, t_t, cached_t, used_model = _extract_usage(res, fallback_model)
            return res, LLMCallMeta(
                model_used=used_model,
                fallback_used=bool(primary_key),
                live_llm=True,
                error_reason=last_err,
                prompt_tokens=p_t,
                completion_tokens=c_t,
                total_tokens=t_t,
                cached_tokens=cached_t,
            )
        except Exception as exc:
            last_err = str(exc)
            logger.error("Fallback streaming LLM (%s) also failed: %s", fallback_model, exc)
            if on_reset is not None:
                on_reset()

    return None, LLMCallMeta(
        model_used="deterministic-fallback-engine",
        fallback_used=bool(primary_key or fallback_key),
        live_llm=False,
        error_reason=last_err or "未配置大模型 API Key，启用确定性规则兜底引擎",
    )
