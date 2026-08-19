"""对 Agent 建议的动作执行确定性授权。

最重要的设计原则是：大模型可以提出建议，但不能自己批准自己的高风险动作。
真正的授权规则由普通 Python 代码控制，结果稳定、可测试、可审计。
"""

from __future__ import annotations

from dataclasses import dataclass

from serviceguard.domain.enums import ActionType, PolicyDecision
from serviceguard.domain.models import ActionRequest

# 私有查询会读取顾客数据，因此即使不修改数据库也必须先验证身份。
PRIVATE_READ_ACTIONS = frozenset({ActionType.QUERY_ORDER, ActionType.QUERY_WARRANTY})
# 会改变业务状态的动作，需要同时满足证据和用户确认要求。
MUTATING_ACTIONS = frozenset(
    {
        ActionType.UPDATE_ORDER,
        ActionType.CANCEL_ORDER,
        ActionType.REFUND,
        ActionType.REPLACEMENT,
    }
)
# 退款、换货还要经过人工审批，Agent 不能直接完成。
HIGH_RISK_ACTIONS = frozenset({ActionType.REFUND, ActionType.REPLACEMENT})


@dataclass(frozen=True)
class PolicyResult:
    """策略判断结果及其可展示、可审计的原因。"""

    decision: PolicyDecision
    reason: str


def evaluate_action(request: ActionRequest) -> PolicyResult:
    """按“身份 → 证据与确认 → 人工审批”的顺序检查动作。"""

    # 第一层：私有查询和写操作都不能跨过身份认证。
    if request.action in PRIVATE_READ_ACTIONS | MUTATING_ACTIONS and not request.identity_verified:
        return PolicyResult(PolicyDecision.BLOCK, "客户身份未认证")

    if request.action in MUTATING_ACTIONS:
        if not request.has_evidence:  # 是否有商务证据支撑
            return PolicyResult(PolicyDecision.BLOCK, "变更操作缺少业务证据支撑")
        if not request.customer_confirmed:  # 用户是否确认
            return PolicyResult(
                PolicyDecision.REQUIRE_CONFIRMATION,
                "客户必须明确确认此变更操作",
            )

    if request.action in HIGH_RISK_ACTIONS:
        return PolicyResult(
            PolicyDecision.REQUIRE_HUMAN_APPROVAL,
            "退款和换货需要人工审核",
        )

    # 没有触发任何限制，才允许动作继续执行。
    return PolicyResult(PolicyDecision.ALLOW, "动作满足确定性安全策略")
    # 第二层：写操作必须以真实业务证据为依据，并得到顾客明确确认。
    # 第三层：即使前面的条件都满足，高风险动作仍然只生成审批请求。
