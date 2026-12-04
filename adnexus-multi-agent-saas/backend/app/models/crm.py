import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUID7Mixin


class LeadCustomer(Base, UUID7Mixin, TimestampMixin):
    __tablename__ = "lead_customers"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    company_name: Mapped[str] = mapped_column(String(160), nullable=False)
    contact_name: Mapped[str] = mapped_column(String(80), nullable=False)
    contact_channel: Mapped[str] = mapped_column(String(64), default="在线工作台", nullable=False)
    product_category: Mapped[str] = mapped_column(String(64), default="短剧CPS", nullable=False)
    billing_mode: Mapped[str] = mapped_column(String(16), default="CPS", nullable=False)
    target_quote: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), nullable=False)
    daily_budget: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"), nullable=False)
    kpi_target: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    intent_level: Mapped[str] = mapped_column(String(8), default="B", nullable=False)  # S | A | B | C
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    long_term_memory: Mapped[str] = mapped_column(Text, default="", nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), default="low", nullable=False)  # low | medium | high
    stage: Mapped[str] = mapped_column(String(32), default="negotiating", nullable=False)
    contract_expire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class FollowUpSOP(Base, UUID7Mixin, TimestampMixin):
    __tablename__ = "follow_up_sops"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    lead_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("lead_customers.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    assigned_agent: Mapped[str] = mapped_column(String(64), default="客户管理Agent", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class OnboardingApplication(Base, UUID7Mixin, TimestampMixin):
    __tablename__ = "onboarding_applications"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    company_name: Mapped[str] = mapped_column(String(160), nullable=False)
    business_license_no: Mapped[str] = mapped_column(String(64), nullable=False)
    qualification_status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    contract_status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    api_key: Mapped[str] = mapped_column(String(96), unique=True, nullable=False)
    api_secret: Mapped[str] = mapped_column(String(96), nullable=False)
    postback_url: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    test_callback_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_callback_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    extra_meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
