import logging
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from sqlalchemy import desc, select

from app.agents.dispatch_logger import emit_dispatch_log
from app.core.database import AsyncSessionLocal
from app.core.langfuse_tracing import langfuse_trace_context, make_langfuse_trace_id
from app.core.llm_gateway import invoke_with_failover
from app.core.runtime_config import get_runtime_settings
from app.models.ad_ops import AnomalyAlert, Campaign, Channel, HourlyStat, SettlementStatement
from app.models.crm import FollowUpSOP, LeadCustomer

logger = logging.getLogger(__name__)


class MonitorGraphState(TypedDict):
    trace_id: str
    langfuse_trace_id: str | None
    tenant_id: str
    campaign_id: str | None
    channel_id: str | None
    force_refresh: bool
    detected_anomalies: list[dict[str, Any]]
    diagnosis_briefs: list[dict[str, Any]]
    created_alerts: list[str]
    model_used: str


async def metric_detector_node(state: MonitorGraphState) -> dict[str, Any]:
    """规则检测节点：识别空耗突增、CVR骤降、结算核减差异过大三类广告联盟核心异常."""
    t0 = time.perf_counter()
    cfg = await get_runtime_settings()
    thresholds = cfg["thresholds"]
    empty_spend_th = float(thresholds.get("empty_spend_threshold", 500.0))
    cvr_drop_th = float(thresholds.get("cvr_drop_ratio_threshold", 0.45))
    deduction_th = float(thresholds.get("deduction_rate_threshold", 15.0))

    detected: list[dict[str, Any]] = []
    tenant_uuid = uuid.UUID(state["tenant_id"])

    async with AsyncSessionLocal() as db:
        # 1. 检测最近 6 小时投放小时数据
        stmt = (
            select(HourlyStat, Campaign, Channel)
            .join(Campaign, HourlyStat.campaign_id == Campaign.id)
            .join(Channel, HourlyStat.channel_id == Channel.id)
            .where(HourlyStat.tenant_id == tenant_uuid)
            .order_by(desc(HourlyStat.stat_hour))
            .limit(40)
        )
        rows = (await db.execute(stmt)).all()
        if rows:
            latest_stat, latest_camp, latest_chan = rows[0]
            # 空耗检测
            if float(latest_stat.spend) >= empty_spend_th and latest_stat.conversions == 0:
                detected.append(
                    {
                        "alert_type": "empty_spend",
                        "severity": "critical",
                        "campaign_id": str(latest_camp.id),
                        "channel_id": str(latest_chan.id),
                        "campaign_name": latest_camp.name,
                        "channel_name": latest_chan.name,
                        "title": f"【空耗告警】{latest_chan.name} - {latest_camp.name} 连续消耗 ¥{float(latest_stat.spend):.0f} 且 0 转化",
                        "snapshot": {
                            "stat_hour": latest_stat.stat_hour.isoformat(),
                            "impressions": latest_stat.impressions,
                            "clicks": latest_stat.clicks,
                            "conversions": latest_stat.conversions,
                            "spend": float(latest_stat.spend),
                            "threshold": empty_spend_th,
                        },
                    }
                )
            # CVR 骤降检测（对比同计划历史均值）
            hist_cvrs = [
                float(r[0].cvr)
                for r in rows[1:]
                if r[0].campaign_id == latest_camp.id and float(r[0].cvr) > 0
            ]
            if hist_cvrs and float(latest_stat.clicks) >= 100:
                avg_cvr = sum(hist_cvrs) / len(hist_cvrs)
                cur_cvr = float(latest_stat.cvr)
                if avg_cvr > 0 and (avg_cvr - cur_cvr) / avg_cvr >= cvr_drop_th:
                    drop_pct = round((avg_cvr - cur_cvr) / avg_cvr * 100, 1)
                    detected.append(
                        {
                            "alert_type": "cvr_plunge",
                            "severity": "high",
                            "campaign_id": str(latest_camp.id),
                            "channel_id": str(latest_chan.id),
                            "campaign_name": latest_camp.name,
                            "channel_name": latest_chan.name,
                            "title": f"【转化暴跌】{latest_camp.name} CVR 环比下跌 {drop_pct}%",
                            "snapshot": {
                                "current_cvr": round(cur_cvr * 100, 2),
                                "baseline_cvr": round(avg_cvr * 100, 2),
                                "drop_pct": drop_pct,
                                "spend": float(latest_stat.spend),
                            },
                        }
                    )

        # 2. 检测结算核减差异过大
        stmt_settle = (
            select(SettlementStatement, Campaign)
            .join(Campaign, SettlementStatement.campaign_id == Campaign.id)
            .where(
                SettlementStatement.tenant_id == tenant_uuid,
                SettlementStatement.deduction_rate >= deduction_th,
                SettlementStatement.status.in_(["pending_confirm", "disputed"]),
            )
            .order_by(desc(SettlementStatement.created_at))
            .limit(3)
        )
        for st_row, camp in (await db.execute(stmt_settle)).all():
            detected.append(
                {
                    "alert_type": "deduction_dispute",
                    "severity": "high",
                    "campaign_id": str(camp.id),
                    "channel_id": str(camp.channel_id),
                    "campaign_name": camp.name,
                    "channel_name": "联合渠道结算",
                    "title": f"【结算核减预警】{camp.name} 核减率达 {float(st_row.deduction_rate):.1f}%（超红线 {deduction_th:.0f}%）",
                    "snapshot": {
                        "channel_conversions": st_row.channel_conversions,
                        "advertiser_valid_conversions": st_row.advertiser_valid_conversions,
                        "deduction_rate": float(st_row.deduction_rate),
                        "gross_amount": float(st_row.gross_amount),
                        "net_payable": float(st_row.net_payable),
                    },
                }
            )

        if not state.get("force_refresh", False) and detected:
            existing_open = (
                await db.execute(
                    select(AnomalyAlert.campaign_id, AnomalyAlert.alert_type).where(
                        AnomalyAlert.tenant_id == tenant_uuid,
                        AnomalyAlert.status == "open",
                    )
                )
            ).all()
            open_keys = {(str(cid) if cid else "", atype) for cid, atype in existing_open}
            detected = [
                d for d in detected if (d.get("campaign_id") or "", d["alert_type"]) not in open_keys
            ]

    await emit_dispatch_log(
        trace_id=state["trace_id"],
        tenant_id=tenant_uuid,
        source_agent="调度中枢",
        target_agent="数据监控Agent",
        event_type="AnomalyScanCompleted",
        span_type="tool",
        step_name="投放与结算异常指标巡检",
        status="success",
        model_used="metric-detector",
        latency_ms=int((time.perf_counter() - t0) * 1000),
        langfuse_trace_id=state.get("langfuse_trace_id"),
        payload={"anomaly_count": len(detected), "types": [d["alert_type"] for d in detected]},
        input_payload={"tenant_id": state["tenant_id"], "force_refresh": state.get("force_refresh", False)},
        output_payload={"anomaly_count": len(detected), "titles": [d["title"] for d in detected]},
    )
    return {"detected_anomalies": detected}


async def data_monitor_agent_node(state: MonitorGraphState, config: RunnableConfig) -> dict[str, Any]:
    """数据监控Agent：针对捕获异常生成专业运营诊断简报与止损建议."""
    anomalies = state.get("detected_anomalies") or []
    if not anomalies:
        return {"diagnosis_briefs": [], "model_used": "none"}

    t0 = time.perf_counter()
    cfg = await get_runtime_settings()
    briefs: list[dict[str, Any]] = []
    model_used = "deterministic-diagnostic-engine"
    total_p_tok = 0
    total_c_tok = 0
    total_t_tok = 0
    total_cached_tok = 0
    any_fallback = False

    for item in anomalies[:3]:
        ai_res, meta = await invoke_with_failover(
            cfg,
            [
                SystemMessage(
                    content="你是广告联盟数据监控Agent。请用120字以内输出中文运营诊断简报：说明异常根因假设、对ROI/毛利的影响，以及立即止损操作建议。"
                ),
                HumanMessage(content=f"异常标题：{item['title']}\n指标快照：{item['snapshot']}"),
            ],
            callbacks=config.get("callbacks"),
            metadata=config.get("metadata"),
        )
        model_used = meta.model_used
        any_fallback = any_fallback or meta.fallback_used
        total_p_tok += meta.prompt_tokens
        total_c_tok += meta.completion_tokens
        total_t_tok += meta.total_tokens
        total_cached_tok += meta.cached_tokens
        if ai_res is not None and ai_res.content:
            brief_text = str(ai_res.content)
        else:
            atype = item["alert_type"]
            snap = item["snapshot"]
            if atype == "empty_spend":
                brief_text = (
                    f"诊断结论：{item['channel_name']} 渠道在最新时段产生 ¥{snap.get('spend')} 纯空耗且 0 转化，"
                    f"疑似 S2S 归因回调断链或落地页加载异常。建议立即自动降权/暂停该子渠道包，并排查 Postback 密钥连通性。"
                )
            elif atype == "cvr_plunge":
                brief_text = (
                    f"诊断结论：{item['campaign_name']} 转化率从均值 {snap.get('baseline_cvr')}% 骤降至 {snap.get('current_cvr')}%（跌幅 {snap.get('drop_pct')}%），"
                    f"存在素材衰退或渠道掺杂低质机刷流量风险。建议收缩出价 15% 并下发素材替换工单。"
                )
            else:
                brief_text = (
                    f"诊断结论：渠道上报 {snap.get('channel_conversions')} 单而甲方仅认 {snap.get('advertiser_valid_conversions')} 单，"
                    f"核减率 {snap.get('deduction_rate')}% 触发对账红线。建议冻结当期渠道打款并要求甲方提供设备号/次留核减明细复核。"
                )
        briefs.append({**item, "diagnosis_brief": brief_text})

    await emit_dispatch_log(
        trace_id=state["trace_id"],
        tenant_id=uuid.UUID(state["tenant_id"]),
        source_agent="数据监控Agent",
        target_agent="客户管理Agent",
        event_type="OperationalBriefGenerated",
        span_type="llm",
        step_name="数据监控 Agent 生成异常诊断简报",
        status="retried_fallback" if any_fallback else "success",
        model_used=model_used,
        fallback_used=any_fallback,
        latency_ms=int((time.perf_counter() - t0) * 1000),
        langfuse_trace_id=state.get("langfuse_trace_id"),
        prompt_tokens=total_p_tok,
        completion_tokens=total_c_tok,
        total_tokens=total_t_tok,
        payload={"briefs": [b["title"] for b in briefs], "cached_tokens": total_cached_tok},
        input_payload={"anomalies": [a["title"] for a in anomalies[:3]]},
        output_payload={"briefs": [{"title": b["title"], "brief": b["diagnosis_brief"]} for b in briefs], "cached_tokens": total_cached_tok},
    )
    return {"diagnosis_briefs": briefs, "model_used": model_used}


async def crm_risk_handoff_node(state: MonitorGraphState) -> dict[str, Any]:
    """联动客户管理Agent：入库异常告警、调高甲方风险等级、创建紧急SOP并可选推送飞书Webhook."""
    briefs = state.get("diagnosis_briefs") or []
    if not briefs:
        return {"created_alerts": []}

    t0 = time.perf_counter()
    cfg = await get_runtime_settings()
    webhook_url = (cfg.get("feishu_webhook_url") or "").strip()
    tenant_uuid = uuid.UUID(state["tenant_id"])
    created_ids: list[str] = []

    async with AsyncSessionLocal() as db:
        lead = (
            await db.execute(select(LeadCustomer).where(LeadCustomer.tenant_id == tenant_uuid).limit(1))
        ).scalar_one_or_none()

        for b in briefs:
            notified = False
            if webhook_url:
                try:
                    async with httpx.AsyncClient(timeout=8.0) as client:
                        await client.post(
                            webhook_url,
                            json={
                                "msg_type": "text",
                                "content": {"text": f"[AdNexus 监控告警] {b['title']}\n{b['diagnosis_brief']}"},
                            },
                        )
                        notified = True
                except Exception as exc:
                    logger.warning("Feishu webhook push failed: %s", exc)

            camp_uuid = uuid.UUID(b["campaign_id"]) if b.get("campaign_id") else None
            chan_uuid = uuid.UUID(b["channel_id"]) if b.get("channel_id") else None

            existing_alert_stmt = select(AnomalyAlert).where(
                AnomalyAlert.tenant_id == tenant_uuid,
                AnomalyAlert.alert_type == b["alert_type"],
                AnomalyAlert.status == "open",
            )
            if camp_uuid is not None:
                existing_alert_stmt = existing_alert_stmt.where(AnomalyAlert.campaign_id == camp_uuid)
            else:
                existing_alert_stmt = existing_alert_stmt.where(AnomalyAlert.campaign_id.is_(None))
            existing_alert = (
                await db.execute(existing_alert_stmt.order_by(desc(AnomalyAlert.created_at)).limit(1))
            ).scalar_one_or_none()

            if existing_alert is not None:
                existing_alert.title = b["title"]
                existing_alert.diagnosis_brief = b["diagnosis_brief"]
                existing_alert.severity = b["severity"]
                existing_alert.metric_snapshot = b["snapshot"]
                existing_alert.notified_webhook = existing_alert.notified_webhook or notified
                created_ids.append(str(existing_alert.id))
            else:
                alert = AnomalyAlert(
                    tenant_id=tenant_uuid,
                    campaign_id=camp_uuid,
                    channel_id=chan_uuid,
                    alert_type=b["alert_type"],
                    severity=b["severity"],
                    title=b["title"],
                    diagnosis_brief=b["diagnosis_brief"],
                    metric_snapshot=b["snapshot"],
                    status="open",
                    notified_webhook=notified,
                )
                db.add(alert)
                await db.flush()
                created_ids.append(str(alert.id))

            if b["alert_type"] == "empty_spend" and camp_uuid is not None:
                camp = (
                    await db.execute(select(Campaign).where(Campaign.id == camp_uuid))
                ).scalar_one_or_none()
                if camp:
                    camp.status = "paused_anomaly"

            if lead is not None:
                lead.risk_level = "high"
                clean_body = re.sub(r"^(?:【[^】]+】\s*)+", "", b["title"]).strip()
                sop_title = f"紧急风控处置：{clean_body}"[:120]
                existing_sop = (
                    await db.execute(
                        select(FollowUpSOP).where(
                            FollowUpSOP.lead_id == lead.id,
                            FollowUpSOP.action_type == "risk_check",
                            FollowUpSOP.status == "pending",
                            FollowUpSOP.title == sop_title,
                        )
                    )
                ).scalar_one_or_none()
                if existing_sop is not None:
                    existing_sop.due_at = datetime.now(UTC) + timedelta(hours=1)
                    existing_sop.notes = b["diagnosis_brief"]
                else:
                    db.add(
                        FollowUpSOP(
                            tenant_id=tenant_uuid,
                            lead_id=lead.id,
                            title=sop_title,
                            action_type="risk_check",
                            due_at=datetime.now(UTC) + timedelta(hours=1),
                            status="pending",
                            assigned_agent="客户管理Agent",
                            notes=b["diagnosis_brief"],
                        )
                    )

        await db.commit()

    await emit_dispatch_log(
        trace_id=state["trace_id"],
        tenant_id=tenant_uuid,
        source_agent="客户管理Agent",
        target_agent="告警通知中心",
        event_type="RiskAlertAndSOPCreated",
        span_type="handoff",
        step_name="客户管理 Agent 入库告警与派发风控 SOP",
        status="success",
        model_used=state.get("model_used", "rule-engine"),
        latency_ms=int((time.perf_counter() - t0) * 1000),
        langfuse_trace_id=state.get("langfuse_trace_id"),
        payload={"alert_ids": created_ids, "count": len(created_ids)},
        input_payload={"brief_count": len(briefs)},
        output_payload={"alert_ids": created_ids, "count": len(created_ids)},
    )
    return {"created_alerts": created_ids}


def route_after_detector(state: MonitorGraphState) -> str:
    return "monitor_agent" if state.get("detected_anomalies") else END


def build_monitor_graph():
    builder = StateGraph(MonitorGraphState)
    builder.add_node("detector", metric_detector_node)
    builder.add_node("monitor_agent", data_monitor_agent_node)
    builder.add_node("crm_risk_handoff", crm_risk_handoff_node)

    builder.add_edge(START, "detector")
    builder.add_conditional_edges(
        "detector",
        route_after_detector,
        {"monitor_agent": "monitor_agent", END: END},
    )
    builder.add_edge("monitor_agent", "crm_risk_handoff")
    builder.add_edge("crm_risk_handoff", END)
    return builder.compile()


async def run_monitor_workflow(
    tenant_id: uuid.UUID,
    trace_id: str | None = None,
    force_refresh: bool = True,
) -> dict[str, Any]:
    graph = build_monitor_graph()
    lf_trace_id = make_langfuse_trace_id()
    tid = trace_id or f"tr_mon_{lf_trace_id[:10]}"
    async with langfuse_trace_context(
        name="anomaly_monitor_workflow",
        trace_id=lf_trace_id,
        as_type="agent",
        user_id=str(tenant_id),
        tags=["anomaly_monitor"],
        input_data={"tenant_id": str(tenant_id), "force_refresh": force_refresh},
    ) as lf_ctx:
        config: dict[str, Any] = {
            "metadata": {
                "langfuse_user_id": str(tenant_id),
                "langfuse_tags": ["anomaly_monitor"],
            }
        }
        if lf_ctx.callback_handler is not None:
            config["callbacks"] = [lf_ctx.callback_handler]
        res = await graph.ainvoke(
            {
                "trace_id": tid,
                "langfuse_trace_id": lf_trace_id,
                "tenant_id": str(tenant_id),
                "campaign_id": None,
                "channel_id": None,
                "force_refresh": force_refresh,
                "detected_anomalies": [],
                "diagnosis_briefs": [],
                "created_alerts": [],
                "model_used": "pending",
            },
            config=config,
        )
        outcome = {
            "trace_id": tid,
            "anomalies_detected": len(res.get("detected_anomalies", [])),
            "created_alerts": res.get("created_alerts", []),
            "diagnosis_briefs": res.get("diagnosis_briefs", []),
        }
        lf_ctx.update(output=outcome)
        return outcome
