import csv
import io
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.monitor_graph import run_monitor_workflow
from app.api.deps import CurrentActor, get_current_actor, get_tenant_db, write_audit_log
from app.models.ad_ops import AnomalyAlert, Campaign, Channel, HourlyStat, SettlementStatement
from app.services.etl_service import inject_ad_traffic_scenario

router = APIRouter(prefix="/reports", tags=["投放报表与结算核对"])


class SimulatorInjectRequest(BaseModel):
    scenario: str  # normal_burst | empty_spend_spike | cvr_plunge | deduction_dispute
    campaign_id: uuid.UUID | None = None


class SettlementStatusRequest(BaseModel):
    status: str  # confirmed | disputed | settled
    discrepancy_note: str | None = None


@router.get("/overview")
async def get_reports_overview(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    stat_rows = (
        await db.execute(
            select(HourlyStat, Campaign, Channel)
            .join(Campaign, HourlyStat.campaign_id == Campaign.id)
            .join(Channel, HourlyStat.channel_id == Channel.id)
            .order_by(desc(HourlyStat.stat_hour))
            .limit(80)
        )
    ).all()

    settlement_rows = (
        await db.execute(
            select(SettlementStatement, Campaign)
            .join(Campaign, SettlementStatement.campaign_id == Campaign.id)
            .order_by(desc(SettlementStatement.created_at))
        )
    ).all()

    alerts = (
        await db.execute(select(AnomalyAlert).order_by(desc(AnomalyAlert.created_at)).limit(20))
    ).scalars().all()

    campaigns = (await db.execute(select(Campaign))).scalars().all()

    return {
        "is_internal": actor.is_internal,
        "campaigns": [
            {
                "id": str(c.id),
                "name": c.name,
                "product_category": c.product_category,
                "billing_mode": c.billing_mode,
                "unit_price": float(c.unit_price),
                "channel_cost_price": float(c.channel_cost_price) if actor.is_internal else None,
                "daily_budget": float(c.daily_budget),
                "status": c.status,
            }
            for c in campaigns
        ],
        "stats": [
            {
                "id": str(s.id),
                "stat_hour": s.stat_hour.isoformat(),
                "campaign_name": camp.name,
                "channel_name": chan.name,
                "billing_mode": camp.billing_mode,
                "impressions": s.impressions,
                "clicks": s.clicks,
                "conversions": s.conversions,
                "spend": float(s.spend),
                "channel_cost": float(s.channel_cost) if actor.is_internal else None,
                "gross_profit": float(s.gross_profit) if actor.is_internal else None,
                "roi": float(s.roi),
                "cvr": round(float(s.cvr) * 100, 2),
                "is_anomaly": s.is_anomaly,
                "anomaly_tag": s.anomaly_tag,
            }
            for s, camp, chan in stat_rows
        ],
        "settlements": [
            {
                "id": str(st.id),
                "campaign_name": camp.name,
                "period_start": st.period_start.isoformat(),
                "period_end": st.period_end.isoformat(),
                "channel_conversions": st.channel_conversions,
                "advertiser_valid_conversions": st.advertiser_valid_conversions,
                "deduction_rate": float(st.deduction_rate),
                "gross_amount": float(st.gross_amount),
                "net_payable": float(st.net_payable),
                "channel_cost_amount": float(st.channel_cost_amount) if actor.is_internal else None,
                "net_profit": float(st.net_profit) if actor.is_internal else None,
                "status": st.status,
                "discrepancy_note": st.discrepancy_note,
            }
            for st, camp in settlement_rows
        ],
        "alerts": [
            {
                "id": str(a.id),
                "alert_type": a.alert_type,
                "severity": a.severity,
                "title": a.title,
                "diagnosis_brief": a.diagnosis_brief,
                "status": a.status,
                "notified_webhook": a.notified_webhook,
                "created_at": a.created_at.isoformat(),
            }
            for a in alerts
        ],
    }


@router.post("/simulator/inject")
async def inject_simulator_data(
    payload: SimulatorInjectRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    """演示控制台：一键注入异常/正常流量数据，并实时唤醒【数据监控Agent -> 客户管理Agent】联动作业."""
    target_tenant = None if actor.is_internal else actor.tenant_id
    etl_res = await inject_ad_traffic_scenario(
        scenario=payload.scenario,
        tenant_id=target_tenant,
        campaign_id=payload.campaign_id,
    )
    monitor_res = await run_monitor_workflow(tenant_id=etl_res["tenant_id"], force_refresh=True)
    await write_audit_log(
        db,
        actor,
        "INJECT_TRAFFIC_SCENARIO",
        "hourly_stat",
        str(etl_res["campaign_id"]),
        {"scenario": payload.scenario, "anomalies": monitor_res["anomalies_detected"]},
    )
    await db.commit()
    return {
        "etl": {
            "campaign_name": etl_res["campaign_name"],
            "channel_name": etl_res["channel_name"],
            "scenario": etl_res["scenario"],
            "spend": etl_res["spend"],
            "conversions": etl_res["conversions"],
        },
        "monitor": monitor_res,
    }


@router.patch("/settlements/{statement_id}")
async def update_settlement_status(
    statement_id: uuid.UUID,
    payload: SettlementStatusRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    st = (
        await db.execute(select(SettlementStatement).where(SettlementStatement.id == statement_id))
    ).scalar_one_or_none()
    if not st:
        raise HTTPException(status_code=404, detail="结算单不存在")
    st.status = payload.status
    if payload.discrepancy_note is not None:
        st.discrepancy_note = payload.discrepancy_note
    await write_audit_log(db, actor, "UPDATE_SETTLEMENT", "settlement_statement", str(st.id), {"status": payload.status})
    await db.commit()
    return {"id": str(st.id), "status": st.status}


@router.patch("/alerts/{alert_id}/resolve")
async def resolve_alert(
    alert_id: uuid.UUID,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    al = (await db.execute(select(AnomalyAlert).where(AnomalyAlert.id == alert_id))).scalar_one_or_none()
    if not al:
        raise HTTPException(status_code=404, detail="告警记录不存在")
    al.status = "resolved"
    await db.commit()
    return {"id": str(al.id), "status": "resolved"}


@router.get("/export")
async def export_reports_csv(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    rows = (
        await db.execute(
            select(HourlyStat, Campaign, Channel)
            .join(Campaign, HourlyStat.campaign_id == Campaign.id)
            .join(Channel, HourlyStat.channel_id == Channel.id)
            .order_by(desc(HourlyStat.stat_hour))
            .limit(200)
        )
    ).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    headers = ["时段", "计划名称", "流量渠道", "模式", "曝光", "点击", "转化", "消耗(元)", "CVR(%)"]
    if actor.is_internal:
        headers.extend(["渠道成本(元)", "毛利(元)"])
    headers.append("异常标记")
    writer.writerow(headers)

    for s, camp, chan in rows:
        row_data = [
            s.stat_hour.strftime("%Y-%m-%d %H:%M"),
            camp.name,
            chan.name,
            camp.billing_mode,
            s.impressions,
            s.clicks,
            s.conversions,
            float(s.spend),
            round(float(s.cvr) * 100, 2),
        ]
        if actor.is_internal:
            row_data.extend([float(s.channel_cost), float(s.gross_profit)])
        row_data.append(s.anomaly_tag or "正常")
        writer.writerow(row_data)

    buf.seek(0)
    return StreamingResponse(
        iter(["\ufeff" + buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="adnexus-reports.csv"'},
    )
