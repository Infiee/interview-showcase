import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.agents.checkpointer import checkpointer_manager
from app.api.v1 import (
    auth,
    chat,
    crm,
    dashboard,
    evals,
    knowledge,
    onboarding,
    orchestrator,
    reports,
    settings as settings_router,
)
from app.core.config import settings
from app.core.database import AsyncSessionLocal, init_db_and_rls
from app.core.langfuse_tracing import shutdown_langfuse
from app.core.redis_client import get_async_redis
from app.mcp.server import mcp_api_router, mcp_router
from app.rag.es_service import es_service
from app.seed.init_seed import seed_all_if_empty

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db_and_rls()
    await checkpointer_manager.startup()
    await seed_all_if_empty()
    try:
        await es_service.bootstrap_and_backfill()
    except Exception as exc:
        logger.warning("ES startup backfill skipped: %s", exc)
    yield
    shutdown_langfuse()
    await checkpointer_manager.shutdown()


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="面向广告联盟的多Agent智能商务与数据运营SaaS",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

API_PREFIX = "/api/v1"


@app.get(f"{API_PREFIX}/health", tags=["系统探针"])
async def health_check():
    pg_ok = False
    redis_ok = False
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
            pg_ok = True
    except Exception:
        pass
    try:
        redis_ok = bool(await get_async_redis().ping())
    except Exception:
        pass
    es_ok = False
    try:
        es_ok = await es_service.ping()
    except Exception:
        pass
    return {
        "status": "healthy" if (pg_ok and redis_ok) else "degraded",
        "postgres": pg_ok,
        "redis": redis_ok,
        "elasticsearch": es_ok,
        "app": settings.APP_NAME,
    }


app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(dashboard.router, prefix=API_PREFIX)
app.include_router(chat.router, prefix=API_PREFIX)
app.include_router(orchestrator.router, prefix=API_PREFIX)
app.include_router(crm.router, prefix=API_PREFIX)
app.include_router(reports.router, prefix=API_PREFIX)
app.include_router(onboarding.router, prefix=API_PREFIX)
app.include_router(knowledge.router, prefix=API_PREFIX)
app.include_router(evals.router, prefix=API_PREFIX)
app.include_router(mcp_api_router, prefix=API_PREFIX)
app.include_router(settings_router.router, prefix=API_PREFIX)
app.include_router(mcp_router)
