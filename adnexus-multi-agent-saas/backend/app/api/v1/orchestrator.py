import asyncio
import json
import math
import traceback
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import desc, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.dispatch_logger import _serialize_event, emit_dispatch_log
from app.api.deps import CurrentActor, get_current_actor
from app.core.config import settings
from app.core.database import get_admin_db
from app.core.langfuse_tracing import (
    build_langfuse_trace_url,
    emit_child_observation,
    flush_langfuse_async,
    langfuse_trace_context,
    make_langfuse_trace_id,
)
from app.core.llm_gateway import fetch_official_provider_balance
from app.core.redis_client import ORCHESTRATOR_STREAM_CHANNEL, async_redis_client
from app.core.runtime_config import get_runtime_settings
from app.models.agent import AgentDispatchLog

router = APIRouter(prefix="/orchestrator", tags=["多Agent调度中枢"])


class FaultDrillRequest(BaseModel):
    scenario: str  # tool_exception | primary_llm_failover


def _percentile(sorted_vals: list[int], q: float) -> int:
    if not sorted_vals:
        return 0
    idx = min(len(sorted_vals) - 1, max(0, math.ceil(len(sorted_vals) * q) - 1))
    return sorted_vals[idx]


def _infer_workflow_label(spans: list[dict[str, Any]]) -> str:
    events = " ".join(s.get("event_type", "") for s in spans)
    if "FaultDrill" in events or any("fault_drill" in str(s.get("payload", {})) for s in spans):
        return "故障演练"
    if "RAG" in events:
        return "混合 RAG"
    if "Anomaly" in events or "OperationalBrief" in events or "RiskAlert" in events:
        return "风控监控"
    if "Approval" in events or "Interrupt" in events:
        return "HITL 审批"
    return "商务聊单"


def _infer_entry_summary(spans: list[dict[str, Any]]) -> str:
    for s in spans:
        inp = s.get("input_payload") or s.get("payload") or {}
        if isinstance(inp, dict):
            for k in ("user_message", "query", "last_message", "message", "title"):
                val = inp.get(k)
                if isinstance(val, str) and val.strip():
                    return val.strip()[:120]
    return spans[0].get("step_name") or spans[0].get("event_type") or "-"


async def _probe_langfuse_health() -> dict[str, Any]:
    base_info = {
        "online": False,
        "version": None,
        "public_url": f"{settings.LANGFUSE_PUBLIC_BASE_URL.rstrip('/')}/project/{settings.LANGFUSE_PROJECT_ID}/traces",
        "project_id": settings.LANGFUSE_PROJECT_ID,
    }
    if not settings.LANGFUSE_ENABLED:
        return base_info
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"{settings.LANGFUSE_BASE_URL.rstrip('/')}/api/public/health")
            if resp.status_code == 200:
                body = resp.json()
                base_info["online"] = body.get("status") == "OK"
                base_info["version"] = body.get("version")
    except Exception:
        pass
    return base_info


@router.get("/logs")
async def list_dispatch_logs(
    limit: int = 50,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    stmt = select(AgentDispatchLog).order_by(desc(AgentDispatchLog.created_at)).limit(limit)
    if not actor.is_internal:
        stmt = stmt.where(AgentDispatchLog.tenant_id == actor.tenant_id)
    rows = (await db.execute(stmt)).scalars().all()
    return {
        "agents": [
            {"name": "调度中枢", "role": "Orchestrator", "status": "online", "desc": "意图路由、跨Agent事件流转、失败重试与HITL中断管控"},
            {"name": "商务对话Agent", "role": "SalesDialog", "status": "online", "desc": "多轮聊单、Milvus混合RAG查价、需求提取与意向评级"},
            {"name": "数据监控Agent", "role": "DataMonitor", "status": "online", "desc": "小时级ETL盯盘、空耗/CVR暴跌/扣量差异诊断简报"},
            {"name": "客户管理Agent", "role": "CustomerCRM", "status": "online", "desc": "自动建档、标签、跟进SOP排期、流失风控与续约预警"},
        ],
        "logs": [_serialize_event(r) for r in rows],
    }


@router.get("/overview")
async def get_orchestrator_overview(
    limit: int = 1200,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    """企业级 Agent 全链路可观测总览：按 trace_id 聚合父子瀑布流、精确 Token 消耗、P50/P95 延迟与官方余额."""
    stmt = select(AgentDispatchLog).order_by(desc(AgentDispatchLog.created_at)).limit(max(50, min(2500, limit)))
    if not actor.is_internal:
        stmt = stmt.where(AgentDispatchLog.tenant_id == actor.tenant_id)
    rows = (await db.execute(stmt)).scalars().all()
    serialized = [_serialize_event(r) for r in rows]

    # 全库 SQL 聚合真实非演练 LLM Token（与 DeepSeek 官方用量字段精确对齐，避免被心跳巡检挤出窗口）
    cst_tz = timezone(timedelta(hours=8))
    today_start = datetime.now(cst_tz).replace(hour=0, minute=0, second=0, microsecond=0)
    tenant_clause = "" if actor.is_internal else "AND tenant_id = :tid"
    tok_sql = text(
        f"""
        SELECT
            COALESCE(SUM(prompt_tokens), 0) AS all_p,
            COALESCE(SUM(completion_tokens), 0) AS all_c,
            COALESCE(SUM(total_tokens), 0) AS all_t,
            COALESCE(SUM(
                CASE WHEN (output_payload->>'cached_tokens') ~ '^[0-9]+$'
                THEN (output_payload->>'cached_tokens')::int ELSE 0 END
            ), 0) AS all_cached,
            COALESCE(SUM(CASE WHEN created_at >= :today_start THEN prompt_tokens ELSE 0 END), 0) AS today_p,
            COALESCE(SUM(CASE WHEN created_at >= :today_start THEN completion_tokens ELSE 0 END), 0) AS today_c,
            COALESCE(SUM(CASE WHEN created_at >= :today_start THEN total_tokens ELSE 0 END), 0) AS today_t,
            COALESCE(SUM(
                CASE WHEN created_at >= :today_start AND (output_payload->>'cached_tokens') ~ '^[0-9]+$'
                THEN (output_payload->>'cached_tokens')::int ELSE 0 END
            ), 0) AS today_cached
        FROM agent_dispatch_logs
        WHERE trace_id NOT LIKE 'tr_drill_%' {tenant_clause}
        """
    )
    tok_params: dict[str, Any] = {"today_start": today_start}
    if not actor.is_internal:
        tok_params["tid"] = actor.tenant_id
    tok_row = (await db.execute(tok_sql, tok_params)).one()

    provider_balance: dict[str, Any] | None = None
    if actor.is_internal:
        runtime_cfg = await get_runtime_settings(db)
        langfuse_status, provider_balance = await asyncio.gather(
            _probe_langfuse_health(),
            fetch_official_provider_balance(runtime_cfg),
        )
    else:
        langfuse_status = await _probe_langfuse_health()

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in serialized:
        grouped[item["trace_id"]].append(item)

    traces: list[dict[str, Any]] = []
    for trace_id, raw_spans in grouped.items():
        spans = sorted(raw_spans, key=lambda x: x["created_at"])
        total_ms = sum(max(0, int(s.get("latency_ms", 0))) for s in spans)
        denom = max(total_ms, 1)
        offset = 0
        enriched_spans: list[dict[str, Any]] = []
        for idx, sp in enumerate(spans):
            dur = max(0, int(sp.get("latency_ms", 0)))
            offset_pct = min(94, round(offset / denom * 100)) if total_ms > 0 else 0
            width_pct = max(6, round(dur / denom * 100)) if total_ms > 0 else max(8, round(100 / len(spans)))
            if offset_pct + width_pct > 100:
                width_pct = max(6, 100 - offset_pct)
            cached_tok = int(
                (sp.get("output_payload") or {}).get("cached_tokens")
                or (sp.get("payload") or {}).get("cached_tokens")
                or 0
            )
            enriched_spans.append(
                {
                    **sp,
                    "cached_tokens": cached_tok,
                    "step_index": idx + 1,
                    "offset_ms": offset,
                    "offset_pct": offset_pct,
                    "width_pct": width_pct,
                }
            )
            offset += dur

        statuses = [s.get("status", "success") for s in enriched_spans]
        error_span = next((s for s in enriched_spans if s.get("status") == "error"), None)
        if error_span is not None:
            overall_status = "error"
        elif "interrupted" in statuses:
            overall_status = "interrupted"
        elif "retried_fallback" in statuses or any(s.get("fallback_used") for s in enriched_spans):
            overall_status = "retried_fallback"
        else:
            overall_status = "success"

        err_detail = (error_span or {}).get("error_detail") or {}
        failed_step = err_detail.get("failed_step") or (error_span or {}).get("step_name")
        error_summary = err_detail.get("error_message")

        lf_tid = next((s.get("langfuse_trace_id") for s in enriched_spans if s.get("langfuse_trace_id")), None)
        p_tokens = sum(int(s.get("prompt_tokens", 0)) for s in enriched_spans)
        c_tokens = sum(int(s.get("completion_tokens", 0)) for s in enriched_spans)
        t_tokens = sum(int(s.get("total_tokens", 0)) for s in enriched_spans)
        c_hit_tokens = sum(int(s.get("cached_tokens", 0)) for s in enriched_spans)

        traces.append(
            {
                "trace_id": trace_id,
                "langfuse_trace_id": lf_tid,
                "langfuse_url": build_langfuse_trace_url(lf_tid) if actor.is_internal else None,
                "workflow_label": _infer_workflow_label(enriched_spans),
                "entry_summary": _infer_entry_summary(enriched_spans),
                "overall_status": overall_status,
                "failed_step": failed_step,
                "error_summary": error_summary,
                "span_count": len(enriched_spans),
                "total_latency_ms": total_ms,
                "prompt_tokens": p_tokens,
                "completion_tokens": c_tokens,
                "total_tokens": t_tokens,
                "cached_tokens": c_hit_tokens,
                "total_cost_rmb": 0.0,
                "models": sorted({s["model_used"] for s in enriched_spans if s.get("model_used")}),
                "started_at": enriched_spans[0]["created_at"],
                "updated_at": enriched_spans[-1]["created_at"],
                "spans": enriched_spans,
            }
        )

    traces.sort(key=lambda t: t["updated_at"], reverse=True)

    latencies = sorted(t["total_latency_ms"] for t in traces)
    total_traces = len(traces)
    error_traces = sum(1 for t in traces if t["overall_status"] == "error")
    failover_traces = sum(1 for t in traces if t["overall_status"] == "retried_fallback")
    interrupted_traces = sum(1 for t in traces if t["overall_status"] == "interrupted")
    success_rate = round((total_traces - error_traces) / max(total_traces, 1) * 100, 1) if total_traces else 100.0

    total_p_tok = int(tok_row[0] or 0)
    total_c_tok = int(tok_row[1] or 0)
    total_tok = int(tok_row[2] or 0)
    total_cached_tok = int(tok_row[3] or 0)
    total_miss_tok = max(0, total_p_tok - total_cached_tok)
    today_p_tok = int(tok_row[4] or 0)
    today_c_tok = int(tok_row[5] or 0)
    today_tok = int(tok_row[6] or 0)
    today_cached_tok = int(tok_row[7] or 0)
    today_miss_tok = max(0, today_p_tok - today_cached_tok)

    def _node_stats(keyword: str) -> dict[str, Any]:
        matched = [
            s
            for s in serialized
            if keyword in s.get("source_agent", "") or keyword in s.get("target_agent", "")
        ]
        cnt = len(matched)
        return {
            "spans": cnt,
            "avg_ms": round(sum(int(s.get("latency_ms", 0)) for s in matched) / cnt) if cnt else 0,
            "errors": sum(1 for s in matched if s.get("status") == "error"),
            "tokens": sum(int(s.get("total_tokens", 0)) for s in matched),
        }

    tool_buckets: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"name": "", "calls": 0, "errors": 0, "total_ms": 0, "tokens": 0}
    )
    for s in serialized:
        ev = s.get("event_type", "")
        if s.get("span_type") in ("tool", "rag", "llm") or ev.startswith("ToolCall:"):
            label = s.get("step_name") or ev
            if ev.startswith("ToolCall:"):
                label = ev.split(":", 1)[1]
            b = tool_buckets[label]
            b["name"] = label
            b["calls"] += 1
            b["total_ms"] += int(s.get("latency_ms", 0))
            b["tokens"] += int(s.get("total_tokens", 0))
            if s.get("status") == "error":
                b["errors"] += 1

    tool_metrics = [
        {
            "name": v["name"],
            "calls": v["calls"],
            "errors": v["errors"],
            "avg_ms": round(v["total_ms"] / max(v["calls"], 1)),
            "tokens": v["tokens"],
        }
        for v in sorted(tool_buckets.values(), key=lambda x: (x["calls"], x["total_ms"]), reverse=True)[:8]
    ]

    return {
        "is_internal": actor.is_internal,
        "langfuse": langfuse_status,
        "provider_balance": provider_balance,
        "kpis": {
            "total_traces": total_traces,
            "total_spans": len(serialized),
            "success_rate_pct": success_rate,
            "error_traces": error_traces,
            "failover_traces": failover_traces,
            "interrupted_traces": interrupted_traces,
            "p50_latency_ms": _percentile(latencies, 0.50),
            "p95_latency_ms": _percentile(latencies, 0.95),
            "avg_latency_ms": round(sum(latencies) / max(len(latencies), 1)) if latencies else 0,
            "total_prompt_tokens": total_p_tok,
            "total_completion_tokens": total_c_tok,
            "total_tokens": total_tok,
            "total_cached_tokens": total_cached_tok,
            "total_cache_miss_tokens": total_miss_tok,
            "today_tokens": today_tok,
            "today_prompt_tokens": today_p_tok,
            "today_completion_tokens": today_c_tok,
            "today_cached_tokens": today_cached_tok,
            "today_cache_miss_tokens": today_miss_tok,
            "total_cost_rmb": 0.0,
        },
        "agent_metrics": {
            "orchestrator": _node_stats("调度"),
            "sales": _node_stats("商务对话"),
            "tools": _node_stats("工具"),
            "monitor": _node_stats("数据监控"),
            "crm": _node_stats("客户管理"),
        },
        "tool_metrics": tool_metrics,
        "traces": traces,
        "logs": serialized[:60],
    }


@router.post("/fault-drill")
async def trigger_fault_drill(
    payload: FaultDrillRequest,
    actor: CurrentActor = Depends(get_current_actor),
):
    """故障演练沙盒：真实通过 Langfuse v3 + AgentDispatchLog 写入报错或主备容灾 Trace，便于现场排障演示."""
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部运营/商务管理员可触发故障演练")

    if payload.scenario not in ("tool_exception", "primary_llm_failover"):
        raise HTTPException(status_code=400, detail="不支持的故障演练场景")

    lf_trace_id = make_langfuse_trace_id()
    trace_id = f"tr_drill_{lf_trace_id[:10]}"

    if payload.scenario == "tool_exception":
        drill_input = {
            "user_message": "【故障演练】客户要求短剧CPS 135%分佣，日预算 -50000 元",
            "scenario": "tool_exception",
        }
        async with langfuse_trace_context(
            name="fault_drill_tool_exception",
            trace_id=lf_trace_id,
            as_type="agent",
            user_id=str(actor.tenant_id),
            session_id="drill-tool-exception",
            tags=["fault_drill", "tool_exception", "error"],
            input_data=drill_input,
        ) as lf_ctx:
            await emit_dispatch_log(
                trace_id=trace_id,
                tenant_id=actor.tenant_id,
                source_agent="调度中枢",
                target_agent="商务对话Agent",
                event_type="FaultDrill:RouteSalesDialog",
                span_type="router",
                step_name="调度中枢意图识别与路由",
                status="success",
                model_used="orchestrator-router",
                latency_ms=14,
                langfuse_trace_id=lf_trace_id,
                payload={"fault_drill": True, **drill_input},
                input_payload=drill_input,
                output_payload={"intent_level": "S", "billing_mode": "CPS"},
            )
            emit_child_observation(
                name="RouteSalesDialog",
                as_type="span",
                trace_id=lf_trace_id,
                input_data=drill_input,
                output_data={"intent_level": "S", "billing_mode": "CPS"},
            )

            llm_args = {
                "product_category": "短剧CPS",
                "billing_mode": "CPS",
                "requested_rate": 135.0,
                "daily_budget": -50000,
            }
            await emit_dispatch_log(
                trace_id=trace_id,
                tenant_id=actor.tenant_id,
                source_agent="商务对话Agent",
                target_agent="大模型网关",
                event_type="FaultDrill:LLMReasoningTurn",
                span_type="llm",
                step_name="商务Agent推理与工具规划",
                status="success",
                model_used="deepseek-chat",
                latency_ms=385,
                langfuse_trace_id=lf_trace_id,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                payload={"fault_drill": True, "simulated_only": True, "planned_tool": "calculate_campaign_quote"},
                input_payload={"user_message": drill_input["user_message"]},
                output_payload={"tool_calls": [{"name": "calculate_campaign_quote", "args": llm_args}]},
            )
            emit_child_observation(
                name="SalesAgentReasoning",
                as_type="generation",
                trace_id=lf_trace_id,
                model="deepseek-chat",
                input_data={"user_message": drill_input["user_message"]},
                output_data={"tool_calls": [{"name": "calculate_campaign_quote", "args": llm_args}]},
            )

            try:
                raise ValueError(
                    "InvalidCampaignQuoteParams: daily_budget=-50000 必须大于 0，且 requested_rate=135.0% 超出有效分佣范围 (0, 100]"
                )
            except Exception as exc:
                tb_str = traceback.format_exc()
                err_detail = {
                    "error_type": type(exc).__name__,
                    "failed_step": "ToolCall:calculate_campaign_quote",
                    "error_message": str(exc),
                    "traceback": tb_str,
                }
                await emit_dispatch_log(
                    trace_id=trace_id,
                    tenant_id=actor.tenant_id,
                    source_agent="商务对话Agent",
                    target_agent="工具与知识库引擎",
                    event_type="ToolCall:calculate_campaign_quote",
                    span_type="tool",
                    step_name="Tool 异常: calculate_campaign_quote",
                    status="error",
                    model_used="deterministic-policy",
                    latency_ms=19,
                    langfuse_trace_id=lf_trace_id,
                    payload={"fault_drill": True, **err_detail},
                    input_payload=llm_args,
                    output_payload={"error": str(exc), "rejected": True},
                    error_detail=err_detail,
                )
                emit_child_observation(
                    name="ToolCall:calculate_campaign_quote",
                    as_type="tool",
                    trace_id=lf_trace_id,
                    input_data=llm_args,
                    output_data=err_detail,
                    level="ERROR",
                    status_message=str(exc),
                )
                lf_ctx.update(level="ERROR", status_message=str(exc), output=err_detail)
    else:
        drill_input = {
            "user_message": "【故障演练】咨询短剧 CPS 标准分佣政策（主模型超时触发 Failover）",
            "scenario": "primary_llm_failover",
        }
        async with langfuse_trace_context(
            name="fault_drill_primary_failover",
            trace_id=lf_trace_id,
            as_type="agent",
            user_id=str(actor.tenant_id),
            session_id="drill-primary-failover",
            tags=["fault_drill", "failover", "retried_fallback"],
            input_data=drill_input,
        ) as lf_ctx:
            await emit_dispatch_log(
                trace_id=trace_id,
                tenant_id=actor.tenant_id,
                source_agent="调度中枢",
                target_agent="商务对话Agent",
                event_type="FaultDrill:RouteSalesDialog",
                span_type="router",
                step_name="调度中枢意图识别与路由",
                status="success",
                model_used="orchestrator-router",
                latency_ms=11,
                langfuse_trace_id=lf_trace_id,
                payload={"fault_drill": True, **drill_input},
                input_payload=drill_input,
                output_payload={"intent_level": "A", "billing_mode": "CPS"},
            )
            fail_err = {
                "error_type": "APITimeoutError",
                "failed_step": "PrimaryLLM:deepseek-chat",
                "error_message": "Primary endpoint read timeout (>3000ms), failing over to backup channel qwen-plus",
            }
            recovered_reply = (
                "【备用通道 qwen-plus 容灾恢复】短剧 CPS 标准刊例分佣为 65.0%，BD 上限 70.0%，默认 T+3 周结。"
            )
            await emit_dispatch_log(
                trace_id=trace_id,
                tenant_id=actor.tenant_id,
                source_agent="商务对话Agent",
                target_agent="大模型网关",
                event_type="ModelFailoverTriggered",
                span_type="llm",
                step_name="主模型超时降级: deepseek-chat → qwen-plus",
                status="retried_fallback",
                model_used="qwen-plus",
                fallback_used=True,
                latency_ms=3180,
                langfuse_trace_id=lf_trace_id,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                payload={"fault_drill": True, "simulated_only": True, "reason": fail_err["error_message"]},
                input_payload={"primary_endpoint": "https://api.deepseek.com/v1", "timeout_ms": 3000},
                output_payload={"recovered_by": "qwen-plus", "reply_preview": recovered_reply},
                error_detail=fail_err,
            )
            emit_child_observation(
                name="PrimaryLLM:deepseek-chat",
                as_type="generation",
                trace_id=lf_trace_id,
                model="deepseek-chat",
                input_data=drill_input,
                output_data=fail_err,
                level="WARNING",
                status_message=fail_err["error_message"],
            )
            emit_child_observation(
                name="FallbackLLM:qwen-plus",
                as_type="generation",
                trace_id=lf_trace_id,
                model="qwen-plus",
                input_data=drill_input,
                output_data={"reply": recovered_reply},
            )
            await emit_dispatch_log(
                trace_id=trace_id,
                tenant_id=actor.tenant_id,
                source_agent="调度中枢",
                target_agent="客户管理Agent",
                event_type="FaultDrill:HighIntentHandoff",
                span_type="handoff",
                step_name="客户管理 Agent 容灾后同步跟进",
                status="success",
                model_used="crm-sop-automation",
                latency_ms=24,
                langfuse_trace_id=lf_trace_id,
                payload={"fault_drill": True, "handoff": "completed"},
                input_payload={"intent_level": "A"},
                output_payload={"sop_created": True},
            )
            lf_ctx.update(level="WARNING", status_message="Recovered via qwen-plus failover", output={"reply": recovered_reply})

    await flush_langfuse_async()
    return {
        "scenario": payload.scenario,
        "trace_id": trace_id,
        "langfuse_trace_id": lf_trace_id,
        "langfuse_url": build_langfuse_trace_url(lf_trace_id),
    }


@router.get("/stream")
async def stream_orchestrator_events(
    request: Request,
    actor: CurrentActor = Depends(get_current_actor),
):
    """基于 Redis PubSub 的 SSE 实时多 Agent 调度流."""

    async def event_generator():
        pubsub = async_redis_client.pubsub()
        await pubsub.subscribe(ORCHESTRATOR_STREAM_CHANNEL)
        try:
            yield f"data: {json.dumps({'type': 'connected', 'actor': actor.name}, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg and msg.get("data"):
                    try:
                        parsed = json.loads(msg["data"])
                        if actor.is_internal or parsed.get("tenant_id") == str(actor.tenant_id):
                            yield f"data: {json.dumps(parsed, ensure_ascii=False)}\n\n"
                    except Exception:
                        pass
                else:
                    yield ": heartbeat\n\n"
                    await asyncio.sleep(1.0)
        finally:
            await pubsub.unsubscribe(ORCHESTRATOR_STREAM_CHANNEL)
            await pubsub.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
