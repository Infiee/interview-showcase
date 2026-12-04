import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.database import AsyncSessionLocal
from app.models.ad_ops import Campaign, Channel, HourlyStat, SettlementStatement


async def inject_ad_traffic_scenario(
    *,
    scenario: str,
    tenant_id: uuid.UUID | None = None,
    campaign_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """广告平台数据采集、归一化与幂等入库引擎（供 Celery ETL 与模拟注入器共用）."""
    async with AsyncSessionLocal() as db:
        stmt = select(Campaign).where(Campaign.status.in_(["active", "paused_anomaly"]))
        if tenant_id:
            stmt = stmt.where(Campaign.tenant_id == tenant_id)
        if campaign_id:
            stmt = stmt.where(Campaign.id == campaign_id)
        campaign = (await db.execute(stmt.limit(1))).scalar_one_or_none()
        if campaign is None:
            campaign = (await db.execute(select(Campaign).limit(1))).scalar_one()

        channel = (await db.execute(select(Channel).where(Channel.id == campaign.channel_id))).scalar_one()
        now_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

        if scenario == "empty_spend_spike":
            impressions = 48500
            clicks = 920
            conversions = 0
            spend = Decimal("1280.00")
            channel_cost = Decimal("1120.00")
            is_anomaly = True
            anomaly_tag = "empty_spend"
        elif scenario == "cvr_plunge":
            impressions = 52000
            clicks = 1400
            conversions = 2
            spend = Decimal("890.00")
            channel_cost = Decimal("760.00")
            is_anomaly = True
            anomaly_tag = "cvr_plunge"
        elif scenario == "deduction_dispute":
            impressions = 61000
            clicks = 1850
            conversions = 84
            spend = Decimal("2100.00")
            channel_cost = Decimal("1450.00")
            is_anomaly = True
            anomaly_tag = "deduction_dispute"
            # 同步插入一条高核减率结算单供监控 Agent 捕获
            db.add(
                SettlementStatement(
                    tenant_id=campaign.tenant_id,
                    campaign_id=campaign.id,
                    period_start=(now_hour - timedelta(days=3)).date(),
                    period_end=now_hour.date(),
                    channel_conversions=420,
                    advertiser_valid_conversions=315,
                    deduction_rate=Decimal("25.00"),
                    gross_amount=Decimal("21000.00"),
                    net_payable=Decimal("15750.00"),
                    channel_cost_amount=Decimal("13800.00"),
                    net_profit=Decimal("1950.00"),
                    status="disputed",
                    discrepancy_note="模拟器注入：甲方回传次留不达标核减 25%，触发结算对账预警。",
                )
            )
        else:
            # normal_burst
            impressions = random.randint(42000, 68000)
            clicks = int(impressions * random.uniform(0.025, 0.036))
            conversions = int(clicks * random.uniform(0.045, 0.065))
            spend = Decimal(str(round(conversions * float(campaign.unit_price), 2)))
            channel_cost = Decimal(str(round(float(spend) * 0.72, 2)))
            is_anomaly = False
            anomaly_tag = None

        gross_profit = spend - channel_cost
        cvr = Decimal(str(round(conversions / max(clicks, 1), 4)))
        roi = Decimal(str(round(float(spend) / max(float(channel_cost), 1.0), 2)))

        # 幂等 Upsert：基于 (stat_hour, campaign_id, channel_id) 唯一约束防止重跑算重账
        upsert_stmt = (
            pg_insert(HourlyStat)
            .values(
                tenant_id=campaign.tenant_id,
                campaign_id=campaign.id,
                channel_id=channel.id,
                stat_hour=now_hour,
                impressions=impressions,
                clicks=clicks,
                conversions=conversions,
                spend=spend,
                channel_cost=channel_cost,
                gross_profit=gross_profit,
                roi=roi,
                cvr=cvr,
                is_anomaly=is_anomaly,
                anomaly_tag=anomaly_tag,
            )
            .on_conflict_do_update(
                constraint="uq_hourly_stat_hour_campaign_channel",
                set_={
                    "impressions": impressions,
                    "clicks": clicks,
                    "conversions": conversions,
                    "spend": spend,
                    "channel_cost": channel_cost,
                    "gross_profit": gross_profit,
                    "roi": roi,
                    "cvr": cvr,
                    "is_anomaly": is_anomaly,
                    "anomaly_tag": anomaly_tag,
                },
            )
        )
        await db.execute(upsert_stmt)
        await db.commit()

        return {
            "tenant_id": campaign.tenant_id,
            "campaign_id": campaign.id,
            "campaign_name": campaign.name,
            "channel_name": channel.name,
            "stat_hour": now_hour.isoformat(),
            "scenario": scenario,
            "spend": float(spend),
            "conversions": conversions,
            "cvr": float(cvr),
        }
