import json
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import desc, select

from app.agents.dispatch_logger import emit_dispatch_log
from app.agents.guardrails import inspect_input_guardrail
from app.agents.tools import lookup_pricing_policy
from app.api.deps import CurrentActor, get_current_actor
from app.core.database import AsyncSessionLocal
from app.core.langfuse_tracing import emit_child_observation, flush_langfuse_async, langfuse_trace_context, make_langfuse_trace_id
from app.core.runtime_config import get_runtime_settings
from app.core.security import decode_access_token
from app.models.ad_ops import AnomalyAlert
from app.models.tenant import Tenant
from app.rag.milvus_service import milvus_rag

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_NAME = "adnexus-alliance-mcp"
MCP_SERVER_VERSION = "1.0.0"

MCP_TOOLS_MANIFEST: list[dict[str, Any]] = [
    {
        "name": "adnexus_search_knowledge",
        "description": "检索 AdNexus 广告联盟合作政策、流量渠道矩阵、S2S Postback 归因规范与结算说明（Milvus Dense + BM25 混合检索 + Rerank 精排）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词或业务问题"},
                "top_k": {"type": "integer", "default": 3, "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "adnexus_calculate_quote",
        "description": "基于 PostgreSQL 刊例政策进行确定性广告联盟报价评估，校验分佣/单价是否突破商务上限并触发主管特批（严禁泄露内部渠道成本底线）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "product_category": {"type": "string", "description": "推广类目，如 短剧CPS / 手游CPA / 工具App CPA"},
                "billing_mode": {"type": "string", "description": "计费模式：CPS / CPA / CPC"},
                "requested_rate": {"type": "number", "description": "客户期望分佣比例(%)或CPA单价(元)"},
                "daily_budget": {"type": "number", "description": "客户预期日预算(元)"},
                "requires_guarantee": {"type": "boolean", "default": False, "description": "是否要求保底ROI/保量赔付"},
            },
            "required": ["product_category", "billing_mode"],
        },
    },
    {
        "name": "adnexus_list_active_alerts",
        "description": "获取 AdNexus 广告联盟最新投放空耗、CVR 暴跌及核减异常监控告警列表",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
            },
        },
    },
]

mcp_router = APIRouter(tags=["MCP 标准协议服务端 (/mcp)"])
mcp_api_router = APIRouter(prefix="/mcp", tags=["MCP 标准协议元信息"])


def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse(content={"jsonrpc": "2.0", "id": req_id, "result": result})


def _jsonrpc_err(req_id: Any, code: int, message: str, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
    )


async def _resolve_optional_actor(request: Request) -> tuple[bool, uuid.UUID | None]:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1].strip()
        try:
            payload = decode_access_token(token)
            role = str(payload.get("role", "advertiser"))
            tid = uuid.UUID(str(payload.get("tenant_id")))
            return role != "advertiser", tid
        except Exception:
            pass
    return False, None


async def _resolve_audit_tenant_id(explicit_tid: uuid.UUID | None) -> uuid.UUID:
    if explicit_tid is not None:
        return explicit_tid
    try:
        async with AsyncSessionLocal() as db:
            tid = (await db.execute(select(Tenant.id).limit(1))).scalar_one_or_none()
            if tid is not None:
                return tid
    except Exception:
        pass
    return uuid.UUID(int=0)


async def _execute_mcp_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    is_internal: bool,
    actor_tenant_id: uuid.UUID | None,
) -> dict[str, Any]:
    if tool_name == "adnexus_search_knowledge":
        query = str(arguments.get("query") or "").strip()
        if not query:
            raise ValueError("Missing required argument: query")
        guard = inspect_input_guardrail(query)
        if guard.get("blocked"):
            return {"blocked": True, "reason": guard.get("reason"), "message": guard.get("safe_reply"), "hits": []}
        top_k = max(1, min(10, int(arguments.get("top_k") or 3)))
        cfg = await get_runtime_settings()
        ret = await milvus_rag.diagnostic_retrieve(
            query=query,
            runtime_cfg=cfg,
            mode="hybrid_rerank",
            top_k=top_k,
            visibility_filter=None if is_internal else "public",
        )
        return {
            "query": query,
            "mode": "hybrid_rerank",
            "visibility_scope": "all" if is_internal else "public",
            "hits": [
                {
                    "doc_title": h.get("doc_title"),
                    "category": h.get("category"),
                    "visibility": h.get("visibility"),
                    "content": h.get("content"),
                    "rerank_score": h.get("rerank_score"),
                    "rrf_score": h.get("rrf_score"),
                }
                for h in (ret.get("hits") or [])
            ],
        }

    if tool_name == "adnexus_calculate_quote":
        product_category = str(arguments.get("product_category") or "短剧CPS")
        billing_mode = str(arguments.get("billing_mode") or "CPS").upper()
        requested_rate = float(arguments["requested_rate"]) if arguments.get("requested_rate") is not None else None
        daily_budget = float(arguments["daily_budget"]) if arguments.get("daily_budget") is not None else None
        requires_guarantee = bool(arguments.get("requires_guarantee", False))

        policy = await lookup_pricing_policy(product_category, billing_mode)
        if policy is None:
            return {
                "policy_matched": "默认标准刊例",
                "billing_mode": billing_mode,
                "standard_quote": 65.0 if billing_mode == "CPS" else 18.0,
                "bd_limit_quote": 70.0 if billing_mode == "CPS" else 16.0,
                "requires_supervisor_approval": requires_guarantee,
            }

        std_q = float(policy.standard_quote)
        bd_lim = float(policy.bd_limit_quote)
        min_budget = float(policy.min_daily_budget)
        mode = policy.billing_mode.upper()
        target = requested_rate if requested_rate is not None else std_q

        breach_reason = None
        if requires_guarantee:
            breach_reason = "客户要求签订保底ROI/保量赔付条款，需触发主管 HITL 特批。"
        elif mode == "CPS" and target > bd_lim:
            breach_reason = f"目标分佣 {target:.1f}% 超出商务自动上限 {bd_lim:.1f}%，需主管特批。"
        elif mode != "CPS" and target < bd_lim:
            breach_reason = f"目标单价 ¥{target:.2f} 低于商务让利底线 ¥{bd_lim:.2f}，需主管特批。"

        # 严禁返回 channel_floor_quote 内部渠道底线
        return {
            "policy_matched": policy.product_category,
            "billing_mode": mode,
            "standard_quote": std_q,
            "bd_limit_quote": bd_lim,
            "requested_rate": target,
            "min_daily_budget": min_budget,
            "budget_ok": (daily_budget or min_budget) >= min_budget,
            "settlement_cycle": policy.settlement_cycle,
            "requires_supervisor_approval": bool(breach_reason),
            "approval_reason": breach_reason,
            "status": "pending_supervisor_approval" if breach_reason else "approved",
        }

    if tool_name == "adnexus_list_active_alerts":
        limit = max(1, min(20, int(arguments.get("limit") or 5)))
        async with AsyncSessionLocal() as db:
            stmt = select(AnomalyAlert).order_by(desc(AnomalyAlert.created_at)).limit(limit)
            if not is_internal and actor_tenant_id is not None:
                stmt = stmt.where(AnomalyAlert.tenant_id == actor_tenant_id)
            rows = (await db.execute(stmt)).scalars().all()
            return {
                "count": len(rows),
                "alerts": [
                    {
                        "id": str(r.id),
                        "alert_type": r.alert_type,
                        "severity": r.severity,
                        "title": r.title,
                        "status": r.status,
                        "diagnosis_summary": (r.diagnosis_brief or "")[:180],
                        "created_at": r.created_at.isoformat(),
                    }
                    for r in rows
                ],
            }

    raise KeyError(f"Unknown MCP tool: {tool_name}")


@mcp_router.get("/mcp")
async def get_mcp_server_discovery():
    """MCP Streamable HTTP 服务发现探针."""
    return {
        "name": MCP_SERVER_NAME,
        "version": MCP_SERVER_VERSION,
        "protocol": f"MCP Streamable HTTP ({MCP_PROTOCOL_VERSION})",
        "status": "online",
        "tools_count": len(MCP_TOOLS_MANIFEST),
        "tools": [t["name"] for t in MCP_TOOLS_MANIFEST],
    }


@mcp_router.post("/mcp")
async def handle_mcp_jsonrpc(request: Request):
    """标准 Model Context Protocol (MCP) JSON-RPC 2.0 端点."""
    try:
        body = await request.json()
    except Exception:
        return _jsonrpc_err(None, -32700, "Parse error: invalid JSON payload", status_code=400)

    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or "method" not in body:
        return _jsonrpc_err(body.get("id") if isinstance(body, dict) else None, -32600, "Invalid JSON-RPC 2.0 Request")

    req_id = body.get("id")
    method = str(body.get("method"))
    params = body.get("params") or {}

    if method.startswith("notifications/") or req_id is None:
        return Response(status_code=202)

    if method == "initialize":
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION},
            },
        )

    if method == "ping":
        return _jsonrpc_ok(req_id, {})

    if method == "tools/list":
        return _jsonrpc_ok(req_id, {"tools": MCP_TOOLS_MANIFEST})

    if method == "resources/list":
        return _jsonrpc_ok(req_id, {"resources": []})

    if method == "prompts/list":
        return _jsonrpc_ok(req_id, {"prompts": []})

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not tool_name:
            return _jsonrpc_err(req_id, -32602, "Invalid params: tool name is required")

        is_internal, actor_tid = await _resolve_optional_actor(request)
        audit_tid = await _resolve_audit_tenant_id(actor_tid)
        lf_trace_id = make_langfuse_trace_id()
        trace_id = f"tr_mcp_{lf_trace_id[:10]}"
        t0 = time.perf_counter()

        async with langfuse_trace_context(
            name=f"mcp_tool:{tool_name}",
            trace_id=lf_trace_id,
            as_type="tool",
            user_id=str(audit_tid),
            session_id=MCP_SERVER_NAME,
            tags=["mcp", tool_name],
            input_data={"method": "tools/call", "name": tool_name, "arguments": arguments},
        ) as lf_ctx:
            try:
                result = await _execute_mcp_tool(
                    tool_name,
                    arguments,
                    is_internal=is_internal,
                    actor_tenant_id=actor_tid,
                )
                latency = int((time.perf_counter() - t0) * 1000)
                emit_child_observation(
                    name=f"MCP:{tool_name}",
                    as_type="tool",
                    trace_id=lf_trace_id,
                    input_data=arguments,
                    output_data=result,
                )
                lf_ctx.update(output=result)
                await flush_langfuse_async()
                await emit_dispatch_log(
                    trace_id=trace_id,
                    tenant_id=audit_tid,
                    source_agent="外部 MCP Client",
                    target_agent="AdNexus MCP Server",
                    event_type=f"MCPToolCall:{tool_name}",
                    span_type="tool",
                    step_name=f"MCP 工具调用: {tool_name}",
                    status="success",
                    model_used="mcp-jsonrpc-2.0",
                    latency_ms=latency,
                    langfuse_trace_id=lf_trace_id,
                    payload={"protocol": MCP_PROTOCOL_VERSION, "tool": tool_name},
                    input_payload={"name": tool_name, "arguments": arguments},
                    output_payload=result,
                )
                return _jsonrpc_ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                )
            except KeyError as exc:
                return _jsonrpc_err(req_id, -32602, str(exc))
            except ValueError as exc:
                return _jsonrpc_err(req_id, -32602, str(exc))
            except Exception as exc:
                latency = int((time.perf_counter() - t0) * 1000)
                lf_ctx.update(level="ERROR", status_message=str(exc), output={"error": str(exc)})
                await flush_langfuse_async()
                await emit_dispatch_log(
                    trace_id=trace_id,
                    tenant_id=audit_tid,
                    source_agent="外部 MCP Client",
                    target_agent="AdNexus MCP Server",
                    event_type=f"MCPToolCall:{tool_name}",
                    span_type="tool",
                    step_name=f"MCP 工具异常: {tool_name}",
                    status="error",
                    model_used="mcp-jsonrpc-2.0",
                    latency_ms=latency,
                    langfuse_trace_id=lf_trace_id,
                    payload={"tool": tool_name},
                    input_payload={"name": tool_name, "arguments": arguments},
                    output_payload={"error": str(exc)},
                    error_detail={"error_type": type(exc).__name__, "failed_step": f"MCP:{tool_name}", "error_message": str(exc)},
                )
                return _jsonrpc_ok(
                    req_id,
                    {"content": [{"type": "text", "text": f"MCP execution error: {exc}"}], "isError": True},
                )

    return _jsonrpc_err(req_id, -32601, f"Method not found: {method}")


@mcp_api_router.get("/info")
async def get_mcp_metadata(actor: CurrentActor = Depends(get_current_actor)):
    """供 /settings 页面展示 MCP 工具清单与外部客户端接入配置."""
    cursor_cfg = {
        "mcpServers": {
            MCP_SERVER_NAME: {
                "url": "http://localhost:3000/mcp",
                "headers": {"Authorization": "Bearer <YOUR_ADNEXUS_JWT_TOKEN>"},
            }
        }
    }
    return {
        "server_name": MCP_SERVER_NAME,
        "server_version": MCP_SERVER_VERSION,
        "protocol_version": MCP_PROTOCOL_VERSION,
        "status": "online",
        "endpoint_url": "http://localhost:3000/mcp",
        "backend_direct_url": "http://localhost:8000/mcp",
        "is_internal": actor.is_internal,
        "tools": MCP_TOOLS_MANIFEST,
        "client_configs": {
            "cursor_mcp_json": json.dumps(cursor_cfg, ensure_ascii=False, indent=2),
            "claude_code_cli": "claude mcp add --transport http adnexus http://localhost:3000/mcp",
        },
    }
