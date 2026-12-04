import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal, apply_rls_context
from app.core.security import decode_access_token
from app.models.tenant import AuditLog, Tenant, User

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class CurrentActor:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role: str  # super_admin | internal_bd | advertiser
    email: str
    name: str
    tenant_name: str
    tenant_code: str
    plan_tier: str

    @property
    def is_internal(self) -> bool:
        return self.role in ("super_admin", "internal_bd")


async def get_current_actor(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    token: str | None = Query(default=None),
) -> CurrentActor:
    raw_token = creds.credentials if creds else token
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录或凭证缺失")
    try:
        payload = decode_access_token(raw_token)
        user_id = uuid.UUID(payload["sub"])
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录凭证已失效或无效")

    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(
                select(User, Tenant).join(Tenant, User.tenant_id == Tenant.id).where(User.id == user_id)
            )
        ).first()
        if not row:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户不存在")
        user, tenant = row
        if not user.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="账号已停用")
        return CurrentActor(
            user_id=user.id,
            tenant_id=tenant.id,
            role=user.role,
            email=user.email,
            name=user.name,
            tenant_name=tenant.name,
            tenant_code=tenant.code,
            plan_tier=tenant.plan_tier,
        )


async def get_tenant_db(
    actor: CurrentActor = Depends(get_current_actor),
) -> AsyncGenerator[AsyncSession, None]:
    """注入当前租户与角色到 PostgreSQL 18 RLS 上下文中，确保数据库级隔离."""
    async with AsyncSessionLocal() as session:
        try:
            await apply_rls_context(session, str(actor.tenant_id), actor.role)
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def write_audit_log(
    db: AsyncSession,
    actor: CurrentActor,
    action: str,
    resource_type: str,
    resource_id: str = "",
    detail: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            actor_name=actor.name,
            actor_role=actor.role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=detail or {},
        )
    )
