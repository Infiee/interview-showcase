import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.agents.dispatch_logger import emit_dispatch_log_sync
from app.agents.monitor_graph import run_monitor_workflow
from app.core.database import SyncSessionLocal
from app.models.crm import FollowUpSOP, LeadCustomer
from app.models.tenant import Tenant
from app.services.etl_service import inject_ad_traffic_scenario
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=120,
    max_retries=3,
)
def pull_and_normalize_ad_stats_task(self, scenario: str = "normal_burst") -> dict:
    """定时拉取外部广告后台投放数据并幂等归一化入库（含指数退避重试）."""
    res = asyncio.run(inject_ad_traffic_scenario(scenario=scenario))
    logger.info("ETL sync completed: %s", res)
    return {"status": "ok", "campaign": res["campaign_name"], "spend": res["spend"]}


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    max_retries=3,
)
def run_anomaly_inspection_task(self) -> dict:
    """定时唤醒数据监控 Agent 扫描各租户投放与结算异常."""
    with SyncSessionLocal() as db:
        tenants = db.execute(select(Tenant).where(Tenant.code != "alliance_hq")).scalars().all()

    total_alerts = 0
    for tenant in tenants:
        res = asyncio.run(run_monitor_workflow(tenant.id, force_refresh=False))
        total_alerts += len(res.get("created_alerts", []))
    return {"checked_tenants": len(tenants), "alerts_created": total_alerts}


@celery_app.task
def scan_sop_and_renewal_task() -> dict:
    """每日扫描逾期跟进 SOP 与即将到期合同，自动触发客户管理 Agent 续约预警."""
    now = datetime.now(UTC)
    warn_deadline = now + timedelta(days=15)
    overdue_count = 0
    renewal_count = 0

    with SyncSessionLocal() as db:
        pending_sops = db.execute(select(FollowUpSOP).where(FollowUpSOP.status == "pending")).scalars().all()
        for sop in pending_sops:
            if sop.due_at < now:
                sop.status = "overdue"
                overdue_count += 1

        expiring_leads = (
            db.execute(
                select(LeadCustomer).where(
                    LeadCustomer.contract_expire_at.is_not(None),
                    LeadCustomer.contract_expire_at <= warn_deadline,
                )
            )
            .scalars()
            .all()
        )
        for lead in expiring_leads:
            exists = db.execute(
                select(FollowUpSOP).where(
                    FollowUpSOP.lead_id == lead.id,
                    FollowUpSOP.action_type == "renewal_reminder",
                    FollowUpSOP.status == "pending",
                )
            ).scalar_one_or_none()
            if not exists:
                db.add(
                    FollowUpSOP(
                        tenant_id=lead.tenant_id,
                        lead_id=lead.id,
                        title=f"【续约提醒】{lead.company_name} 框架合同即将到期",
                        action_type="renewal_reminder",
                        due_at=now + timedelta(days=1),
                        status="pending",
                        assigned_agent="客户管理Agent",
                        notes="合同将在15天内到期，请商务主动联系推进年度返点续签。",
                    )
                )
                renewal_count += 1
                emit_dispatch_log_sync(
                    trace_id=f"tr_ren_{lead.id.hex[:8]}",
                    tenant_id=lead.tenant_id,
                    source_agent="调度中枢",
                    target_agent="客户管理Agent",
                    event_type="ContractRenewalWarning",
                    status="success",
                    model_used="celery-beat-scanner",
                    payload={"company": lead.company_name},
                )
        db.commit()

    return {"overdue_marked": overdue_count, "renewal_reminders_created": renewal_count}
