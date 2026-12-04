from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentActor, get_current_actor
from app.core.database import get_admin_db
from app.evals.suite import DATASET_SIZE, run_golden_eval_suite
from app.models.agent import SystemRuleConfig

router = APIRouter(prefix="/evals", tags=["Agent 与 RAG 自动化基准评测"])


@router.get("/latest")
async def get_latest_eval_report(
    actor: CurrentActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_admin_db),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部研发与商务管理员可查看 Golden 基准评测报告")

    row = (
        await db.execute(select(SystemRuleConfig).where(SystemRuleConfig.config_key == "latest_eval_report"))
    ).scalar_one_or_none()

    if row is None or not row.value_json:
        return {"has_report": False, "report": None, "dataset_size": DATASET_SIZE}
    return {"has_report": True, "report": row.value_json, "dataset_size": DATASET_SIZE}


@router.post("/run")
async def trigger_golden_eval_run(
    actor: CurrentActor = Depends(get_current_actor),
):
    if not actor.is_internal:
        raise HTTPException(status_code=403, detail="仅内部研发与商务管理员可执行回归评测")

    report = await run_golden_eval_suite(actor_name=actor.name, tenant_id=actor.tenant_id)
    return {"has_report": True, "report": report, "dataset_size": DATASET_SIZE}
