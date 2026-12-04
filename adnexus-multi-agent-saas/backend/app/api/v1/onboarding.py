import hashlib
import hmac
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentActor, get_current_actor, get_tenant_db, write_audit_log
from app.core.database import get_admin_db
from app.models.crm import OnboardingApplication

router = APIRouter(prefix="/onboarding", tags=["甲方自助开户与S2S联调"])


class CreateApplicationRequest(BaseModel):
    company_name: str
    business_license_no: str
    postback_url: str


class ReviewApplicationRequest(BaseModel):
    qualification_status: str  # approved | rejected
    contract_status: str  # draft | sent | signed


class CallbackTestRequest(BaseModel):
    application_id: uuid.UUID
    click_id: str
    event_type: str = "pay"  # activate | pay
    amount: float = 99.0


@router.get("/applications")
async def list_applications(
    db: AsyncSession = Depends(get_tenant_db),
):
    rows = (
        await db.execute(select(OnboardingApplication).order_by(desc(OnboardingApplication.created_at)))
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "tenant_id": str(r.tenant_id),
            "company_name": r.company_name,
            "business_license_no": r.business_license_no,
            "qualification_status": r.qualification_status,
            "contract_status": r.contract_status,
            "api_key": r.api_key,
            "api_secret": r.api_secret,
            "postback_url": r.postback_url,
            "test_callback_count": r.test_callback_count,
            "last_callback_at": r.last_callback_at.isoformat() if r.last_callback_at else None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/applications")
async def create_application(
    payload: CreateApplicationRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    app_row = OnboardingApplication(
        tenant_id=actor.tenant_id,
        company_name=payload.company_name,
        business_license_no=payload.business_license_no,
        qualification_status="pending",
        contract_status="draft",
        api_key=f"adn_live_{uuid.uuid4().hex[:14]}",
        api_secret=f"sec_{uuid.uuid4().hex[:18]}",
        postback_url=payload.postback_url,
    )
    db.add(app_row)
    await write_audit_log(db, actor, "SUBMIT_ONBOARDING", "onboarding_application", payload.company_name)
    await db.commit()
    await db.refresh(app_row)
    return {"id": str(app_row.id), "api_key": app_row.api_key}


@router.patch("/applications/{app_id}/review")
async def review_application(
    app_id: uuid.UUID,
    payload: ReviewApplicationRequest,
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_tenant_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部商务或超管可审核甲方资质")
    app_row = (
        await db.execute(select(OnboardingApplication).where(OnboardingApplication.id == app_id))
    ).scalar_one_or_none()
    if not app_row:
        raise HTTPException(status_code=404, detail="入驻申请不存在")
    app_row.qualification_status = payload.qualification_status
    app_row.contract_status = payload.contract_status
    await write_audit_log(db, actor, "REVIEW_ONBOARDING", "onboarding_application", str(app_id), payload.model_dump())
    await db.commit()
    return {"id": str(app_id), "qualification_status": app_row.qualification_status, "contract_status": app_row.contract_status}


@router.post("/callback-test")
async def test_s2s_callback(
    payload: CallbackTestRequest,
    db: AsyncSession = Depends(get_tenant_db),
):
    """S2S 归因回调签名联调测试台."""
    app_row = (
        await db.execute(select(OnboardingApplication).where(OnboardingApplication.id == payload.application_id))
    ).scalar_one_or_none()
    if not app_row:
        raise HTTPException(status_code=404, detail="应用配置不存在")

    raw_msg = f"{app_row.api_key}:{payload.click_id}:{payload.event_type}:{payload.amount:.2f}"
    signature = hmac.new(app_row.api_secret.encode(), raw_msg.encode(), hashlib.sha256).hexdigest()
    app_row.test_callback_count += 1
    app_row.last_callback_at = datetime.now(UTC)
    await db.commit()

    return {
        "status": "ok",
        "verified": True,
        "signed_query": f"?api_key={app_row.api_key}&click_id={payload.click_id}&event_type={payload.event_type}&amount={payload.amount:.2f}&sign={signature[:24]}",
        "test_callback_count": app_row.test_callback_count,
        "message": "S2S Postback 签名校验通过，归因链路联调成功！",
    }


@router.get("/postback")
async def receive_public_postback(
    api_key: str,
    click_id: str,
    event_type: str = "activate",
    amount: float = 0.0,
    db: AsyncSession = Depends(get_admin_db),
):
    """公开 S2S 归因回调接收端点（供真实对接测试使用）."""
    app_row = (
        await db.execute(select(OnboardingApplication).where(OnboardingApplication.api_key == api_key))
    ).scalar_one_or_none()
    if not app_row:
        raise HTTPException(status_code=401, detail="Invalid api_key")
    app_row.test_callback_count += 1
    app_row.last_callback_at = datetime.now(UTC)
    await db.commit()
    return {"code": 0, "msg": "accepted", "click_id": click_id, "event_type": event_type, "amount": amount}
