from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentActor, get_current_actor
from app.core.database import get_admin_db
from app.core.security import create_access_token, verify_password
from app.models.tenant import Tenant, User

router = APIRouter(prefix="/auth", tags=["认证与视角切换"])


class LoginRequest(BaseModel):
    email: str
    password: str


class SwitchPersonaRequest(BaseModel):
    email: str


def _build_token_response(user: User, tenant: Tenant) -> dict:
    token = create_access_token(
        subject=str(user.id),
        tenant_id=str(tenant.id),
        role=user.role,
        email=user.email,
        name=user.name,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "role": user.role,
            "title": user.title,
            "tenant_id": str(tenant.id),
            "tenant_name": tenant.name,
            "tenant_code": tenant.code,
            "plan_tier": tenant.plan_tier,
        },
    }


@router.post("/login")
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_admin_db)):
    row = (
        await db.execute(
            select(User, Tenant).join(Tenant, User.tenant_id == Tenant.id).where(User.email == payload.email)
        )
    ).first()
    if not row or not verify_password(payload.password, row[0].password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="邮箱或密码错误")
    return _build_token_response(row[0], row[1])


@router.get("/demo-personas")
async def list_demo_personas(db: AsyncSession = Depends(get_admin_db)):
    """返回可一键切换的演示身份列表（覆盖超管/内部商务/甲方广告主，用于面试秒切对比RLS权限）."""
    rows = (
        await db.execute(
            select(User, Tenant)
            .join(Tenant, User.tenant_id == Tenant.id)
            .where(User.is_active.is_(True))
            .order_by(User.created_at)
        )
    ).all()
    return [
        {
            "email": u.email,
            "name": u.name,
            "role": u.role,
            "title": u.title,
            "tenant_id": str(t.id),
            "tenant_name": t.name,
            "tenant_code": t.code,
            "plan_tier": t.plan_tier,
        }
        for u, t in rows
    ]


@router.post("/switch-persona")
async def switch_persona(payload: SwitchPersonaRequest, db: AsyncSession = Depends(get_admin_db)):
    """演示专用视角秒切接口：签发目标角色真实 JWT（后端 PostgreSQL RLS 同步切换）."""
    row = (
        await db.execute(
            select(User, Tenant).join(Tenant, User.tenant_id == Tenant.id).where(User.email == payload.email)
        )
    ).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="演示角色不存在")
    return _build_token_response(row[0], row[1])


@router.get("/me")
async def get_me(actor: CurrentActor = Depends(get_current_actor)):
    return {
        "id": str(actor.user_id),
        "email": actor.email,
        "name": actor.name,
        "role": actor.role,
        "tenant_id": str(actor.tenant_id),
        "tenant_name": actor.tenant_name,
        "tenant_code": actor.tenant_code,
        "plan_tier": actor.plan_tier,
        "is_internal": actor.is_internal,
    }
