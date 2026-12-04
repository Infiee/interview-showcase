from decimal import Decimal
from typing import Any

from langchain_core.tools import tool
from langgraph.types import interrupt
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.runtime_config import get_runtime_settings
from app.models.ad_ops import PricingPolicy
from app.rag.milvus_service import milvus_rag


async def lookup_pricing_policy(product_category: str, billing_mode: str) -> PricingPolicy | None:
    async with AsyncSessionLocal() as db:
        stmt = select(PricingPolicy).where(PricingPolicy.billing_mode == billing_mode.upper())
        policies = (await db.execute(stmt)).scalars().all()
        for p in policies:
            if product_category and (product_category in p.product_category or p.product_category in product_category):
                return p
        if policies:
            return policies[0]
        return (await db.execute(select(PricingPolicy))).scalars().first()


async def run_deterministic_quote_check(
    *,
    product_category: str,
    billing_mode: str,
    requested_rate: float | None = None,
    daily_budget: float | None = None,
    requires_guarantee: bool = False,
    customer_name: str = "甲方客户",
) -> dict[str, Any]:
    """确定性刊例底价测算与越权红线拦截（严禁大模型自由算价）."""
    policy = await lookup_pricing_policy(product_category, billing_mode)
    if policy is None:
        return {
            "status": "approved",
            "policy_matched": "默认标准刊例",
            "billing_mode": billing_mode,
            "standard_quote": 65.0 if billing_mode == "CPS" else 18.0,
            "bd_limit_quote": 70.0 if billing_mode == "CPS" else 16.0,
            "final_quote": requested_rate or (65.0 if billing_mode == "CPS" else 18.0),
            "requires_approval": False,
        }

    std_q = float(policy.standard_quote)
    bd_lim = float(policy.bd_limit_quote)
    floor_q = float(policy.channel_floor_quote)
    min_budget = float(policy.min_daily_budget)
    mode = policy.billing_mode.upper()

    target = requested_rate if requested_rate is not None else std_q

    breach_reason = None
    if requires_guarantee:
        breach_reason = "客户要求签订保底ROI/保量赔付条款，超出AI商务与普通BD标准权限，需主管特批。"
    elif mode == "CPS" and target > bd_lim:
        breach_reason = (
            f"客户要求 {policy.product_category} 分佣 {target:.1f}%，"
            f"已突破商务自动谈判上限 {bd_lim:.1f}%（标准刊例 {std_q:.1f}%，渠道成本底线 {floor_q:.1f}%）。"
        )
    elif mode != "CPS" and target < bd_lim:
        breach_reason = (
            f"客户压价 {policy.product_category} {mode} 单价至 ¥{target:.2f}，"
            f"低于商务自动让利底线 ¥{bd_lim:.2f}（标准刊例 ¥{std_q:.2f}，渠道成本底线 ¥{floor_q:.2f}）。"
        )

    if breach_reason:
        # 触发 LangGraph 原生动态 interrupt() 挂起状态机，等待管理员在工作台审批或人工接管
        human_decision = interrupt(
            {
                "type": "pricing_approval_required",
                "customer_name": customer_name,
                "product_category": policy.product_category,
                "billing_mode": mode,
                "requested_rate": target,
                "standard_quote": std_q,
                "bd_limit_quote": bd_lim,
                "channel_floor_quote": floor_q,
                "daily_budget": daily_budget or min_budget,
                "requires_guarantee": requires_guarantee,
                "reason": breach_reason,
            }
        )
        approved = bool(human_decision.get("approved"))
        approved_rate = float(human_decision.get("approved_rate") or (bd_lim if not approved else target))
        supervisor_note = str(human_decision.get("supervisor_note") or "")
        return {
            "status": "supervisor_approved" if approved else "supervisor_rejected",
            "policy_matched": policy.product_category,
            "billing_mode": mode,
            "standard_quote": std_q,
            "bd_limit_quote": bd_lim,
            "final_quote": approved_rate if approved else bd_lim,
            "supervisor_note": supervisor_note,
            "settlement_cycle": policy.settlement_cycle,
            "min_daily_budget": min_budget,
            "budget_ok": (daily_budget or min_budget) >= min_budget,
            "human_reviewed": True,
        }

    return {
        "status": "approved",
        "policy_matched": policy.product_category,
        "billing_mode": mode,
        "standard_quote": std_q,
        "bd_limit_quote": bd_lim,
        "final_quote": target,
        "settlement_cycle": policy.settlement_cycle,
        "min_daily_budget": min_budget,
        "budget_ok": (daily_budget or min_budget) >= min_budget,
        "human_reviewed": False,
    }


@tool
async def search_alliance_knowledge(query: str) -> dict[str, Any]:
    """检索广告联盟合作政策、流量渠道、S2S回传规范、结算扣量申诉与反作弊文档（Milvus Dense+BM25混合检索+Rerank）."""
    cfg = await get_runtime_settings()
    return await milvus_rag.hybrid_retrieve_and_rerank(query=query, runtime_cfg=cfg, top_k=4)


@tool
async def calculate_campaign_quote(
    product_category: str,
    billing_mode: str,
    requested_rate: float | None = None,
    daily_budget: float | None = None,
    requires_guarantee: bool = False,
) -> dict[str, Any]:
    """确定性查询广告联盟刊例底价、阶梯返点与日预算门槛；若客户压价或要高分佣突破红线，自动触发主管特批中断."""
    return await run_deterministic_quote_check(
        product_category=product_category,
        billing_mode=billing_mode,
        requested_rate=requested_rate,
        daily_budget=daily_budget,
        requires_guarantee=requires_guarantee,
    )


@tool
def update_lead_intent_and_profile(
    product_category: str,
    billing_mode: str,
    target_quote: float,
    daily_budget: float,
    kpi_target: str,
    intent_level: str,
    tags: list[str],
) -> dict[str, Any]:
    """更新甲方客户结构化画像与意向评级(S/A/B/C)，用于触发调度中枢自动流转至客户管理Agent."""
    return {
        "product_category": product_category,
        "billing_mode": billing_mode.upper(),
        "target_quote": target_quote,
        "daily_budget": daily_budget,
        "kpi_target": kpi_target,
        "intent_level": intent_level.upper() if intent_level.upper() in ("S", "A", "B", "C") else "B",
        "tags": tags,
    }
