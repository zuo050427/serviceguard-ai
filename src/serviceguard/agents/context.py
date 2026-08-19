"""把多轮历史转成受控检索上下文，并判断当前问题是否必须先澄清。"""

from __future__ import annotations

from dataclasses import replace

from serviceguard.agents.gateway import (
    is_cancel_action_request,
    is_refund_action_request,
    is_replacement_action_request,
)
from serviceguard.agents.schemas import AgentRequest, ClarificationDecision, TriageDecision
from serviceguard.domain.enums import Intent

_FOLLOW_UP_MARKERS = (
    "它",
    "这个",
    "那个",
    "刚才",
    "上面",
    "那就",
    "然后呢",
    "怎么办",
    "多久",
    "呢",
)
_VAGUE_MESSAGES = {
    "帮我处理一下",
    "帮我看看",
    "怎么办",
    "继续",
    "那个呢",
    "这个呢",
}


def contextualize_request(request: AgentRequest) -> AgentRequest:
    """必要时把最近历史拼成独立检索问题；不修改原始 message 和可信业务字段。"""

    if request.retrieval_query is not None or not request.history:
        return request
    normalized = request.message.strip().lower()
    needs_history = len(normalized) <= 24 and any(
        marker in normalized for marker in _FOLLOW_UP_MARKERS
    )
    if not needs_history:
        return request

    # 历史只作为不可信文本背景，并限制轮数和长度，避免无限增长占满上下文。
    recent = request.history[-4:]
    background = "；".join(f"{item.role}:{item.content.strip()[:160]}" for item in recent)
    query = f"历史对话：{background}\n当前问题：{request.message.strip()}"
    return replace(request, retrieval_query=query[:500])


def assess_clarification(
    request: AgentRequest,
    triage: TriageDecision,
) -> ClarificationDecision | None:
    """用确定性规则发现缺失目标或含糊意图，避免 Agent 自行猜测。"""

    message = request.message.strip()
    action_requested = (
        is_refund_action_request(request)
        or is_replacement_action_request(request)
        or is_cancel_action_request(request)
    )
    if action_requested and request.order_id is None:
        return ClarificationDecision(
            question="请提供需要处理的订单号，例如 order-001。",
            missing_fields=["order_id"],
            reason="订单变更不能从聊天历史中猜测目标订单",
        )
    if triage.intent in {Intent.REFUND, Intent.REPLACEMENT} and request.ticket_id is None:
        return ClarificationDecision(
            question="退款或换货需要关联售后工单，请提供工单号；如果还没有工单，我可以先协助建单。",
            missing_fields=["ticket_id"],
            reason="高风险动作必须绑定同一顾客的正式工单",
        )
    if triage.intent is Intent.ORDER_STATUS:
        asks_ticket = any(word in message for word in ("工单", "售后单"))
        if asks_ticket and request.ticket_id is None:
            return ClarificationDecision(
                question="请提供需要查询的工单号，例如 ticket-001。",
                missing_fields=["ticket_id"],
                reason="私有工单查询缺少明确目标",
            )
        if not asks_ticket and request.order_id is None:
            return ClarificationDecision(
                question="请提供需要查询的订单号，例如 order-001。",
                missing_fields=["order_id"],
                reason="私有订单查询缺少明确目标",
            )
    if message in _VAGUE_MESSAGES or triage.confidence < 0.55:
        return ClarificationDecision(
            question="请告诉我你想查询订单、排查设备故障，还是办理退款或换货？",
            missing_fields=["intent"],
            reason="当前请求不足以安全确定处理目标",
        )
    return None
