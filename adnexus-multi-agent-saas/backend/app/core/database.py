import asyncio
import logging
from collections.abc import AsyncGenerator

from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.models import Base

logger = logging.getLogger(__name__)

RLS_TABLES = [
    "lead_customers",
    "follow_up_sops",
    "onboarding_applications",
    "campaigns",
    "hourly_stats",
    "settlement_statements",
    "anomaly_alerts",
    "chat_sessions",
    "chat_messages",
]

async_engine = create_async_engine(
    settings.async_pg_dsn,
    pool_pre_ping=True,
    pool_size=15,
    max_overflow=15,
)

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)

sync_engine = create_engine(
    settings.sync_pg_dsn,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=10,
)

SyncSessionLocal = sessionmaker(
    bind=sync_engine,
    class_=Session,
    expire_on_commit=False,
    autoflush=False,
)


async def get_admin_db() -> AsyncGenerator[AsyncSession, None]:
    """管理员/系统级异步会话（用于认证、种子初始化与全局配置）."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def apply_rls_context(session: AsyncSession, tenant_id: str, role: str) -> None:
    """在当前事务中切换为非超级用户 ad_saas_app 并注入 PostgreSQL RLS 会话变量."""
    await session.execute(text("SET LOCAL ROLE ad_saas_app"))
    await session.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )
    await session.execute(
        text("SELECT set_config('app.current_role', :role, true)"),
        {"role": role},
    )


async def init_db_and_rls() -> None:
    """等待 PostgreSQL 18 就绪、创建表结构并挂载原生 Row-Level Security 策略."""
    for attempt in range(15):
        try:
            async with async_engine.begin() as conn:
                await conn.execute(text("SELECT 1"))
            break
        except Exception as exc:
            if attempt == 14:
                raise
            logger.warning("Waiting for PostgreSQL 18 (%s/15): %s", attempt + 1, exc)
            await asyncio.sleep(2)

    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

        # Idempotent schema upgrades for existing KnowledgeDocument tables
        await conn.execute(
            text(
                """
                ALTER TABLE knowledge_documents ADD COLUMN IF NOT EXISTS visibility VARCHAR(24) NOT NULL DEFAULT 'internal';
                ALTER TABLE knowledge_documents ADD COLUMN IF NOT EXISTS source_type VARCHAR(32) NOT NULL DEFAULT 'seed';
                ALTER TABLE knowledge_documents ADD COLUMN IF NOT EXISTS chunk_size INTEGER NOT NULL DEFAULT 420;
                ALTER TABLE knowledge_documents ADD COLUMN IF NOT EXISTS chunk_overlap INTEGER NOT NULL DEFAULT 70;
                ALTER TABLE knowledge_documents ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS span_type VARCHAR(32) NOT NULL DEFAULT 'agent';
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS step_name VARCHAR(120) NOT NULL DEFAULT '';
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS langfuse_trace_id VARCHAR(64);
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS prompt_tokens INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS completion_tokens INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS total_tokens INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS estimated_cost_rmb NUMERIC(12, 6) NOT NULL DEFAULT 0.000000;
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS input_payload JSONB;
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS output_payload JSONB;
                ALTER TABLE agent_dispatch_logs ADD COLUMN IF NOT EXISTS error_detail JSONB;
                ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS status VARCHAR(24) NOT NULL DEFAULT 'completed';
                """
            )
        )

        # 创建 NOBYPASSRLS 应用角色（PostgreSQL 超级用户默认绕过 RLS，必须切至非特权角色才会生效）
        await conn.execute(
            text(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ad_saas_app') THEN
                        CREATE ROLE ad_saas_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
                    END IF;
                END
                $$;
                """
            )
        )
        await conn.execute(text("GRANT USAGE ON SCHEMA public TO ad_saas_app"))
        await conn.execute(text("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ad_saas_app"))
        await conn.execute(text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO ad_saas_app"))

        for table in RLS_TABLES:
            await conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            await conn.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
            await conn.execute(text(f"DROP POLICY IF EXISTS tenant_isolation_policy ON {table}"))
            await conn.execute(
                text(
                    f"""
                    CREATE POLICY tenant_isolation_policy ON {table}
                    USING (
                        current_setting('app.current_role', true) IN ('super_admin', 'internal_bd')
                        OR tenant_id::text = current_setting('app.current_tenant_id', true)
                    )
                    WITH CHECK (
                        current_setting('app.current_role', true) IN ('super_admin', 'internal_bd')
                        OR tenant_id::text = current_setting('app.current_tenant_id', true)
                    )
                    """
                )
            )
    logger.info("PostgreSQL 18 tables & RLS policies initialized cleanly.")
