"""与 Web 框架、数据库和大模型无关的领域数据对象。

这里仅表达“业务数据长什么样”，因此可以被任意上层复用，也容易单独测试。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import uuid4

from serviceguard.domain.enums import ActionType, Intent, PolicyDecision, RiskLevel


@dataclass(frozen=True)
class EvidenceRef:
    """一条可追溯证据，只保存来源、编号和用于展示的摘录。"""

    source_type: str
    source_id: str
    excerpt: str

    def __post_init__(self) -> None:
        """证据的来源、编号和摘录都不能为空。"""

        # frozen dataclass 仍可以在创建时校验，之后则不能被悄悄篡改。
        if not self.source_type.strip():
            raise ValueError("source_type cannot be empty")
        if not self.source_id.strip():
            raise ValueError("source_id cannot be empty")
        if not self.excerpt.strip():
            raise ValueError("excerpt cannot be empty")


@dataclass(frozen=True)
class ServiceRequest:
    """进入客服系统的原始请求。UUID 和 UTC 时间由程序自动生成。"""

    customer_id: str  # 用户id
    message: str
    request_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        """校验顾客、消息和最大输入长度。"""

        # 尽早拒绝空值和超长输入，后续各层便可以信任这个对象。
        if not self.customer_id.strip():
            raise ValueError("customer_id cannot be empty")
        if not self.message.strip():
            raise ValueError("message cannot be empty")
        if len(self.message) > 4_000:
            raise ValueError("message exceeds 4000 characters")


@dataclass(frozen=True)
class ActionRequest:
    """交给安全策略判断的动作上下文，而不是直接执行动作。"""

    action: ActionType  # 想做什么
    customer_id: str  # 谁想做
    identity_verified: bool  # 身份是否登记
    has_evidence: bool  # 是否有证据
    customer_confirmed: bool = False  # 用户是否确认
    amount_fen: int | None = None  # 涉及金额

    def __post_init__(self) -> None:
        """确保动作顾客存在且金额不能为负。"""

        if not self.customer_id.strip():
            raise ValueError("customer_id cannot be empty")
        if self.amount_fen is not None and self.amount_fen < 0:
            raise ValueError("amount_fen cannot be negative")


@dataclass(frozen=True)
class AgentDecision:
    """Agent 的结构化判断，包含意图、风险、建议动作和证据。"""

    intent: Intent  # 识别意图
    risk: RiskLevel  # 风险等级
    proposed_action: ActionType  # agent建议执行的动作
    policy_decision: PolicyDecision  # 策略引擎最终裁决
    reason: str  # 必有有理由
    evidence: tuple[EvidenceRef, ...] = ()  # 支撑决策证据链

    def __post_init__(self) -> None:
        """保证决策始终带有可解释理由。"""

        if not self.reason.strip():
            raise ValueError("reason cannot be empty")
