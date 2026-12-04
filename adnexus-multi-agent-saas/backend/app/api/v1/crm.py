import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentActor, get_current_actor, get_tenant_db, write_audit_log
from app.models.crm import FollowUpSOP, LeadCustomer

router = APIRouter(prefix="/crm", tags=["客户CRM与SOP跟进"])


class SOPStatusUpdate(BaseModel):
    status: str  # pending | completed | overdue
    notes: str | None = None


class LeadMemoryUpdate(BaseModel):
    long_term_memory: str
    risk_level: str | None = None
    intent_level: str | None = None


@router.get("/leads")
async def list_leads(
    db: AsyncSession = Depends(get_tenant_db),
):
    leads = (await db.execute(select(LeadCustomer).order_by(desc(LeadCustomer.updated_at)))).scalars().all()
    sops = (await db.execute(select(FollowUpSOP).order_by(FollowUpSOP.due_at))).scalars().all()

    sop_map: dict[str, list[dict]] = {}
    for s in sops:
        lid = str(s.lead_id)
        sop_map.setdefault(lid, []).append(
            {
                "id": str(s.id),
                "title": s.title,
                "action_type": s.action_type,
                "due_at": s.due_at.isoformat(),
                "status": s.status,
                "assigned_agent": s.assigned_agent,
                "notes": s.notes,
            }
        )

    now = datetime.now(UTC)
    return {
        "leads": [
            {
                "id": str(l.id),
                "tenant_id": str(l.tenant_id),
                "company_name": l.company_name,
                "contact_name": l.contact_name,
                "contact_channel": l.contact_channel,
                "product_category": l.product_category,
                "billing_mode": l.billing_mode,
                "target_quote": float(l.target_quote),
                "daily_budget": float(l.daily_budget),
                "kpi_target": l.kpi_target,
                "intent_level": l.intent_level,
                "tags": l.tags,
                "long_term_memory": l.long_term_memory,
                "risk_level": l.risk_level,
                "stage": l.stage,
                "contract_expire_at": l.contract_expire_at.isoformat() if l.contract_expire_at else None,
                "days_to_expire": (
                    (l.contract_expire_at - now).days if l.contract_expire_at else None
                ),
                "sops": sop_map.get(str(l.id), []),
            }
            for l in leads
        ]
    }


@router.patch("/sops/{sop_id}")
async def update_sop_status(
    sop_id: uuid.UUID,
    payload: SOPStatusUpdate,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    sop = (await db.execute(select(FollowUpSOP).where(FollowUpSOP.id == sop_id))).scalar_one_or_none()
    if not sop:
        raise HTTPException(status_code=404, detail="SOP 任务不存在")
    sop.status = payload.status
    if payload.notes is not None:
        sop.notes = payload.notes
    await write_audit_log(db, actor, "UPDATE_SOP", "follow_up_sop", str(sop.id), {"status": payload.status})
    await db.commit()
    return {"id": str(sop.id), "status": sop.status}


@router.patch("/leads/{lead_id}")
async def update_lead(
    lead_id: uuid.UUID,
    payload: LeadMemoryUpdate,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    lead = (await db.execute(select(LeadCustomer).where(LeadCustomer.id == lead_id))).scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="客户档案不存在")
    lead.long_term_memory = payload.long_term_memory
    if payload.risk_level:
        lead.risk_level = payload.risk_level
    if payload.intent_level:
        lead.intent_level = payload.intent_level
    await write_audit_log(db, actor, "UPDATE_LEAD_MEMORY", "lead_customer", str(lead.id), {})
    await db.commit()
    return {"id": str(lead.id), "updated": True}
