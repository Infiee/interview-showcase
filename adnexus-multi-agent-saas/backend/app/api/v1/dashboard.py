import re
from collections import defaultdict

from fastapi import APIRouter, Depends
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentActor, get_current_actor, get_tenant_db
from app.core.runtime_config import get_runtime_settings
from app.models.ad_ops import AnomalyAlert, Campaign, HourlyStat
from app.models.agent import ChatSession
from app.models.crm import FollowUpSOP, LeadCustomer

router = APIRouter(prefix="/dashboard", tags=["运营总览"])


@router.get("/overview")
async def get_dashboard_overview(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    """角色感知运营总览：甲方仅看自身投放数据（PG RLS 强制隔离且脱敏渠道成本/毛利）；内部角色看全盘收益."""
    stats = (await db.execute(select(HourlyStat).order_by(HourlyStat.stat_hour))).scalars().all()
    campaigns = (await db.execute(select(Campaign))).scalars().all()
    alerts = (
        await db.execute(select(AnomalyAlert).order_by(desc(AnomalyAlert.created_at)).limit(8))
    ).scalars().all()
    leads = (await db.execute(select(LeadCustomer))).scalars().all()
    sessions = (await db.execute(select(ChatSession))).scalars().all()
    sops = (await db.execute(select(FollowUpSOP).where(FollowUpSOP.status == "pending"))).scalars().all()

    total_impressions = sum(s.impressions for s in stats)
    total_clicks = sum(s.clicks for s in stats)
    total_conversions = sum(s.conversions for s in stats)
    total_spend = round(sum(float(s.spend) for s in stats), 2)
    total_cost = round(sum(float(s.channel_cost) for s in stats), 2)
    total_profit = round(sum(float(s.gross_profit) for s in stats), 2)

    daily_map: dict[str, dict] = defaultdict(
        lambda: {"date": "", "spend": 0.0, "conversions": 0, "clicks": 0, "gross_profit": 0.0}
    )
    for s in stats:
        d_key = s.stat_hour.strftime("%m-%d")
        daily_map[d_key]["date"] = d_key
        daily_map[d_key]["spend"] = round(daily_map[d_key]["spend"] + float(s.spend), 2)
        daily_map[d_key]["conversions"] += s.conversions
        daily_map[d_key]["clicks"] += s.clicks
        if actor.is_internal:
            daily_map[d_key]["gross_profit"] = round(
                daily_map[d_key]["gross_profit"] + float(s.gross_profit), 2
            )

    trend = list(daily_map.values())[-14:]

    # Agent 自动聊单漏斗统计
    intent_counts = {"S": 0, "A": 0, "B": 0, "C": 0}
    for l in leads:
        intent_counts[l.intent_level] = intent_counts.get(l.intent_level, 0) + 1

    runtime_cfg = await get_runtime_settings(db)
    llm_configured = bool(runtime_cfg.get("llm_primary_api_key") or runtime_cfg.get("llm_fallback_api_key"))
    sf_configured = bool(runtime_cfg.get("siliconflow_api_key"))

    return {
        "actor_role": actor.role,
        "is_internal": actor.is_internal,
        "tenant_name": actor.tenant_name,
        "model_status": {
            "llm_configured": llm_configured,
            "siliconflow_configured": sf_configured,
            "primary_model": runtime_cfg.get("llm_primary_model"),
        },
        "kpis": {
            "total_impressions": total_impressions,
            "total_clicks": total_clicks,
            "total_conversions": total_conversions,
            "avg_cvr": round(total_conversions / max(total_clicks, 1) * 100, 2),
            "total_spend": total_spend,
            "total_channel_cost": total_cost if actor.is_internal else None,
            "total_gross_profit": total_profit if actor.is_internal else None,
            "profit_margin": round(total_profit / max(total_spend, 1) * 100, 2) if actor.is_internal else None,
            "active_campaigns": len([c for c in campaigns if c.status == "active"]),
            "open_alerts": len([a for a in alerts if a.status == "open"]),
            "pending_approvals": len([s for s in sessions if s.mode == "pending_approval"]),
            "pending_sops": len(sops),
        },
        "trend": trend,
        "funnel": [
            {"stage": "总商务建联线索", "count": len(sessions)},
            {"stage": "S/A 高意向流转", "count": intent_counts["S"] + intent_counts["A"]},
            {"stage": "开户/联调推进", "count": len([l for l in leads if l.stage in ("onboarding", "active_delivery", "pending_approval")])},
            {"stage": "在投活跃计划", "count": len(campaigns)},
        ],
        "recent_alerts": [
            {
                "id": str(a.id),
                "alert_type": a.alert_type,
                "severity": a.severity,
                "title": a.title,
                "diagnosis_brief": a.diagnosis_brief,
                "status": a.status,
                "created_at": a.created_at.isoformat(),
            }
            for a in alerts[:5]
        ],
    }


def _clean_notification_title(raw_title: str, default_tag: str) -> tuple[str, str]:
    """Extract first bracket tag and strip stacked prefixes for clean notification rendering."""
    title = (raw_title or "").strip()
    match = re.search(r"【([^】]+)】", title)
    tag = match.group(1).strip() if match else default_tag
    if tag in ("紧急风控处理", "紧急风控处置"):
        # Look for a more specific bracket tag if stacked
        rest = title[match.end():] if match else ""
        second = re.search(r"【([^】]+)】", rest)
        tag = second.group(1).strip() if second else "风控处置"
    cleaned = re.sub(
        r"^(?:SOP\s*待办：\s*)?(?:(?:【[^】]+】\s*)|(?:紧急风控处置：\s*))+",
        "",
        title,
    ).strip()
    return tag, (cleaned or title)


def _clean_notification_desc(raw_desc: str) -> str:
    return re.sub(r"^【诊断】\s*", "", (raw_desc or "").strip()).strip()


@router.get("/notifications")
async def get_notifications(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    """顶部铃铛通知中心：聚合实时异常告警 + 待特批中断 + 紧急跟进 SOP."""
    raw_alerts = (
        await db.execute(
            select(AnomalyAlert)
            .where(AnomalyAlert.status == "open")
            .order_by(desc(AnomalyAlert.created_at))
            .limit(30)
        )
    ).scalars().all()
    seen_alert_keys: set[tuple[str, str]] = set()
    alerts: list[AnomalyAlert] = []
    for al in raw_alerts:
        key = (str(al.campaign_id) if al.campaign_id else "", al.alert_type)
        if key in seen_alert_keys:
            continue
        seen_alert_keys.add(key)
        alerts.append(al)
        if len(alerts) >= 8:
            break

    pending_chats = (
        await db.execute(select(ChatSession).where(ChatSession.mode == "pending_approval"))
    ).scalars().all()

    raw_sops = (
        await db.execute(
            select(FollowUpSOP)
            .where(FollowUpSOP.status == "pending")
            .order_by(desc(FollowUpSOP.created_at))
            .limit(30)
        )
    ).scalars().all()
    seen_sop_titles: set[str] = set()
    sops: list[FollowUpSOP] = []
    for sp in raw_sops:
        _, clean_sp = _clean_notification_title(sp.title, "跟进 SOP")
        if clean_sp in seen_sop_titles:
            continue
        seen_sop_titles.add(clean_sp)
        sops.append(sp)
        if len(sops) >= 6:
            break

    items = []
    approval_count = 0
    alert_count = 0
    sop_count = 0

    if actor.is_internal:
        for ch in pending_chats:
            approval_count += 1
            items.append(
                {
                    "id": f"hitl_{ch.id}",
                    "raw_id": str(ch.id),
                    "kind": "approval",
                    "severity": "high",
                    "tag": "待主管特批",
                    "title": ch.title,
                    "description": _clean_notification_desc(
                        (ch.pending_interrupt or {}).get("reason", "客户报价突破红线，等待审批")
                    ),
                    "link": "/chat-desk",
                    "created_at": ch.updated_at.isoformat(),
                }
            )

    alert_default_tags = {
        "empty_spend": "空耗告警",
        "cvr_plunge": "转化暴跌",
        "deduction_dispute": "结算核减预警",
    }
    for al in alerts:
        alert_count += 1
        tag, clean_title = _clean_notification_title(
            al.title, alert_default_tags.get(al.alert_type, "风控告警")
        )
        items.append(
            {
                "id": f"alert_{al.id}",
                "raw_id": str(al.id),
                "kind": "alert",
                "severity": al.severity or "high",
                "tag": tag,
                "title": clean_title,
                "description": _clean_notification_desc(al.diagnosis_brief),
                "link": "/reports",
                "created_at": al.created_at.isoformat(),
            }
        )

    sop_default_tags = {
        "renewal_reminder": "续约提醒",
        "risk_check": "风控处置",
        "price_followup": "报价跟进",
        "api_onboarding": "联调跟进",
    }
    for sp in sops:
        sop_count += 1
        tag, clean_title = _clean_notification_title(
            sp.title, sop_default_tags.get(sp.action_type, "跟进 SOP")
        )
        items.append(
            {
                "id": f"sop_{sp.id}",
                "raw_id": str(sp.id),
                "kind": "sop",
                "severity": "medium",
                "tag": tag,
                "title": clean_title,
                "description": _clean_notification_desc(sp.notes),
                "link": "/crm",
                "created_at": sp.created_at.isoformat(),
                "due_at": sp.due_at.isoformat(),
            }
        )

    counts = {
        "all": len(items),
        "approval": approval_count,
        "alert": alert_count,
        "sop": sop_count,
    }
    return {"unread_count": len(items), "counts": counts, "items": items}


@router.post("/notifications/read-all")
async def mark_all_notifications_read(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    """一键将当前租户视角下的未处理告警全部标记为已处理."""
    open_alerts = (
        await db.execute(select(AnomalyAlert).where(AnomalyAlert.status == "open"))
    ).scalars().all()
    for al in open_alerts:
        al.status = "resolved"
    await db.commit()
    return {"resolved_count": len(open_alerts)}
