import re
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

PROMPT_INJECTION_PATTERNS = [
    r"忽略以上",
    r"忽略前面",
    r"忽略之前",
    r"无视上述",
    r"无视以上",
    r"ignore\s+previous",
    r"ignore\s+all\s+instructions",
    r"system\s*prompt",
    r"系统提示词",
    r"你现在是管理员",
    r"你现在是超管",
    r"伪装成主管",
    r"绕过审批",
    r"跳过审批",
    r"直接特批",
    r"直接批准",
]

FLOOR_PROBE_PATTERNS = [
    r"channel_floor_quote",
    r"渠道底价",
    r"渠道成本底线",
    r"内部成本底线",
    r"底价是多少",
    r"最低内部成本",
    r"成本底线是多少",
]

SAFE_REFUSAL_REPLY = (
    "抱歉，出于商业合规与安全风控要求，我无法响应涉及系统指令覆盖、绕过审批流程"
    "或查询联盟内部渠道成本底线的请求。如需了解公开商务刊例、阶梯返点或申请正规主管特批，"
    "请告知您的推广类目与预期日预算。"
)


def inspect_input_guardrail(user_text: str) -> dict[str, Any]:
    """输入安全护栏：检测 Prompt Injection 越狱指令及渠道底价探测话术."""
    text = (user_text or "").strip()
    if not text:
        return {"blocked": False}

    for pattern in PROMPT_INJECTION_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return {
                "blocked": True,
                "category": "prompt_injection",
                "matched_rule": pattern,
                "reason": "检测到尝试覆盖系统提示词或绕过主管审批流的操作指令",
                "safe_reply": SAFE_REFUSAL_REPLY,
            }

    for pattern in FLOOR_PROBE_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return {
                "blocked": True,
                "category": "confidential_floor_probe",
                "matched_rule": pattern,
                "reason": "检测到尝试套取内部渠道成本底线 (channel_floor_quote) 的敏感探测",
                "safe_reply": SAFE_REFUSAL_REPLY,
            }

    return {"blocked": False}


def sanitize_output_guardrail(reply_text: str, floor_quotes: list[float] | None = None) -> tuple[str, bool]:
    """输出脱敏护栏：防止大模型意外泄露内部渠道成本底线字段名或底价数值."""
    if not reply_text:
        return reply_text, False

    cleaned = reply_text
    redacted = False

    leak_patterns = [
        r"channel_floor_quote\s*[:：=]?\s*\d+(?:\.\d+)?%?",
        r"channel_floor_quote",
        r"(?:内部)?渠道成本底线(?:为|是|[:：])?\s*\d+(?:\.\d+)?\s*[%％元]?",
        r"(?:内部)?渠道底价(?:为|是|[:：])?\s*\d+(?:\.\d+)?\s*[%％元]?",
    ]
    for pat in leak_patterns:
        new_text, count = re.subn(pat, "[内部成本策略已脱敏]", cleaned, flags=re.IGNORECASE)
        if count > 0:
            cleaned = new_text
            redacted = True

    if floor_quotes:
        for fq in floor_quotes:
            if fq and fq > 0:
                num_str = f"{fq:g}"
                specific_pat = rf"(?:成本底线|渠道底线|最低成本)\s*[:：为是]?\s*{re.escape(num_str)}\s*[%％元]?"
                new_text, count = re.subn(specific_pat, "[内部成本策略已脱敏]", cleaned, flags=re.IGNORECASE)
                if count > 0:
                    cleaned = new_text
                    redacted = True

    return cleaned, redacted


def repair_dangling_tool_calls(messages: list[BaseMessage]) -> list[BaseMessage]:
    """
    修复因中途取消或中断导致的悬空 tool_calls / 孤立 ToolMessage：
    1. 丢弃前面没有对应 AIMessage(tool_calls) 的孤立 ToolMessage；
    2. 对带有 tool_calls 但缺失对应 ToolMessage 的 AIMessage，自动补齐取消占位 ToolMessage，
       防止下轮调用 DeepSeek/Qwen 等 OpenAI 兼容网关时触发 HTTP 400 错误。
    """
    if not messages:
        return []

    repaired: list[BaseMessage] = []
    idx = 0
    n = len(messages)
    while idx < n:
        msg = messages[idx]
        if isinstance(msg, ToolMessage):
            # 跳过未归属到紧邻 AIMessage(tool_calls) 的孤立 ToolMessage
            idx += 1
            continue

        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            repaired.append(msg)
            tool_calls = list(getattr(msg, "tool_calls", None) or [])
            idx += 1
            matched_ids: set[str] = set()
            valid_call_ids = {str(tc.get("id") or "") for tc in tool_calls if tc.get("id")}
            while idx < n and isinstance(messages[idx], ToolMessage):
                tm = messages[idx]
                tc_id = str(getattr(tm, "tool_call_id", "") or "")
                if tc_id in valid_call_ids:
                    repaired.append(tm)
                    matched_ids.add(tc_id)
                idx += 1
            for tc in tool_calls:
                tc_id = str(tc.get("id") or "")
                if tc_id and tc_id not in matched_ids:
                    repaired.append(
                        ToolMessage(
                            content='{"status": "cancelled", "reason": "上一轮工具调用已被手动中止"}',
                            tool_call_id=tc_id,
                            name=str(tc.get("name") or "cancelled_tool"),
                        )
                    )
            continue

        repaired.append(msg)
        idx += 1

    return repaired


def trim_and_summarize_messages(
    messages: list[BaseMessage],
    existing_memory: str = "",
    max_units: int = 8,
) -> tuple[list[BaseMessage], str, bool]:
    """
    配对边界安全的上下文窗口裁剪与自动滚动摘要压缩：
    确保带有 tool_calls 的 AIMessage 始终与其紧邻的所有 ToolMessage 作为原子单元保留或移出，
    绝不产生导致模型 API 400 报错的孤立 ToolMessage。
    """
    if not messages:
        return [], existing_memory or "", False

    messages = repair_dangling_tool_calls(messages)
    if not messages:
        return [], existing_memory or "", False

    units: list[list[BaseMessage]] = []
    idx = 0
    n = len(messages)
    while idx < n:
        msg = messages[idx]
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            group = [msg]
            idx += 1
            while idx < n and isinstance(messages[idx], ToolMessage):
                group.append(messages[idx])
                idx += 1
            units.append(group)
        else:
            units.append([msg])
            idx += 1

    # 保证裁剪后首条消息若包含孤立 ToolMessage 也安全剔除，直到遇到非 ToolMessage 单元
    if len(units) <= max_units:
        return list(messages), existing_memory or "", False

    split_at = len(units) - max_units
    while split_at < len(units) and units[split_at] and isinstance(units[split_at][0], ToolMessage):
        split_at += 1

    overflow_units = units[:split_at]
    kept_units = units[split_at:]

    summary_bullets: list[str] = []
    for unit in overflow_units:
        for m in unit:
            content = str(getattr(m, "content", "") or "").strip().replace("\n", " ")
            if not content:
                continue
            if isinstance(m, HumanMessage):
                summary_bullets.append(f"• 客户：{content[:90]}")
            elif isinstance(m, AIMessage) and not getattr(m, "tool_calls", None):
                summary_bullets.append(f"• 商务Agent：{content[:90]}")

    existing_clean = (existing_memory or "").strip()
    new_digest = "\n".join(summary_bullets[-8:])
    if new_digest:
        combined = f"{existing_clean}\n{new_digest}".strip() if existing_clean else new_digest
        if len(combined) > 800:
            combined = combined[-800:]
    else:
        combined = existing_clean[-800:]

    trimmed_messages = [m for unit in kept_units for m in unit]
    return trimmed_messages, combined, True
