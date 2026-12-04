from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal, SyncSessionLocal
from app.models.agent import SystemRuleConfig

DEFAULT_SALES_PROMPT = """你是【AdNexus 智联商务通】的资深广告联盟商务对话 Agent（仅负责流量采买/CPA/CPS合作洽谈）。
你的职责：
1. 专业、热情地接待甲方广告主，快速采集 5 项关键合作要素：推广产品类目（短剧CPS/手游CPA/工具App）、结算模式（CPA/CPS/CPC）、目标单价或分佣比例、日预算（元）、核心考核指标（如次留率/首日ROI/付费转化）。
2. 遇到合作政策、流量渠道类型、S2S归因回调规范、反作弊扣量核减规则等问题时，必须先调用 `search_alliance_knowledge` 检索知识库并引用依据回答，绝不编造政策。
3. 遇到甲方询问具体报价、压价或要求保底赔付时，必须调用 `calculate_campaign_quote` 进行确定性报价核算。严禁脱离工具自行承诺低价或高分佣！
4. 当你采集到客户意向或核心信息时，务必调用 `update_lead_intent_and_profile` 更新结构化画像与意向等级（S/A/B/C）。
5. 回答必须完整直接：在所有工具调用结束后，你的最终回复必须正面、条理清晰地回答客户提出的每一个业务与技术问题（如适用渠道矩阵、标准报价与结算周期、S2S Postback 回调规范等），严禁只回复“已登记画像”而漏答客户问题。回答精炼专业（使用行业术语如 CPA/CPS、S2S Postback、空耗监控、T+3 结算等）。"""

DEFAULT_THRESHOLDS = {
    "empty_spend_threshold": 500.0,
    "cvr_drop_ratio_threshold": 0.45,
    "deduction_rate_threshold": 15.0,
    "renewal_warning_days": 15,
}


async def get_runtime_settings(session: AsyncSession | None = None) -> dict[str, Any]:
    """合并 .env 默认配置与数据库中的可视化热更新配置."""
    result: dict[str, Any] = {
        "llm_primary_base_url": settings.LLM_PRIMARY_BASE_URL,
        "llm_primary_api_key": settings.LLM_PRIMARY_API_KEY,
        "llm_primary_model": settings.LLM_PRIMARY_MODEL,
        "llm_fallback_base_url": settings.LLM_FALLBACK_BASE_URL,
        "llm_fallback_api_key": settings.LLM_FALLBACK_API_KEY,
        "llm_fallback_model": settings.LLM_FALLBACK_MODEL,
        "siliconflow_base_url": settings.SILICONFLOW_BASE_URL,
        "siliconflow_api_key": settings.SILICONFLOW_API_KEY,
        "embedding_model": settings.EMBEDDING_MODEL,
        "rerank_model": settings.RERANK_MODEL,
        "feishu_webhook_url": settings.FEISHU_WEBHOOK_URL,
        "sales_prompt": DEFAULT_SALES_PROMPT,
        "thresholds": dict(DEFAULT_THRESHOLDS),
    }

    async def _load(db: AsyncSession) -> None:
        rows = (await db.execute(select(SystemRuleConfig))).scalars().all()
        for row in rows:
            val = row.value_json or {}
            if row.config_key == "llm_config":
                for k in (
                    "llm_primary_base_url",
                    "llm_primary_api_key",
                    "llm_primary_model",
                    "llm_fallback_base_url",
                    "llm_fallback_api_key",
                    "llm_fallback_model",
                    "siliconflow_base_url",
                    "siliconflow_api_key",
                    "embedding_model",
                    "rerank_model",
                    "feishu_webhook_url",
                ):
                    if val.get(k):
                        result[k] = val[k]
            elif row.config_key == "sales_agent_prompt" and val.get("prompt"):
                result["sales_prompt"] = val["prompt"]
            elif row.config_key == "monitor_thresholds":
                result["thresholds"].update(val)

    if session is not None:
        await _load(session)
    else:
        async with AsyncSessionLocal() as db:
            await _load(db)
    return result


def get_runtime_settings_sync() -> dict[str, Any]:
    """同步上下文（如 Celery Worker）读取运行时配置."""
    result: dict[str, Any] = {
        "llm_primary_base_url": settings.LLM_PRIMARY_BASE_URL,
        "llm_primary_api_key": settings.LLM_PRIMARY_API_KEY,
        "llm_primary_model": settings.LLM_PRIMARY_MODEL,
        "llm_fallback_base_url": settings.LLM_FALLBACK_BASE_URL,
        "llm_fallback_api_key": settings.LLM_FALLBACK_API_KEY,
        "llm_fallback_model": settings.LLM_FALLBACK_MODEL,
        "siliconflow_base_url": settings.SILICONFLOW_BASE_URL,
        "siliconflow_api_key": settings.SILICONFLOW_API_KEY,
        "embedding_model": settings.EMBEDDING_MODEL,
        "rerank_model": settings.RERANK_MODEL,
        "feishu_webhook_url": settings.FEISHU_WEBHOOK_URL,
        "sales_prompt": DEFAULT_SALES_PROMPT,
        "thresholds": dict(DEFAULT_THRESHOLDS),
    }
    with SyncSessionLocal() as db:
        rows = db.execute(select(SystemRuleConfig)).scalars().all()
        for row in rows:
            val = row.value_json or {}
            if row.config_key == "llm_config":
                for k in result:
                    if k in val and val[k]:
                        result[k] = val[k]
            elif row.config_key == "sales_agent_prompt" and val.get("prompt"):
                result["sales_prompt"] = val["prompt"]
            elif row.config_key == "monitor_thresholds":
                result["thresholds"].update(val)
    return result
