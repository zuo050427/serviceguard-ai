"""四种编排模式共同使用的强类型输入、决策、工具轨迹和最终输出。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from serviceguard.domain.enums import ActionType, AgentMode, Intent, RiskLevel
from serviceguard.domain.models import EvidenceRef


class Specialist(StrEnum):
    """多 Agent 模式中的专家角色；不同角色拥有不同工具白名单。"""

    KNOWLEDGE = "knowledge"
    ORDER = "order"
    SUPPORT = "support"
    POLICY = "policy"


class OutcomeStatus(StrEnum):
    """一次客服请求处理完毕后的业务状态。"""

    COMPLETED = "completed"
    NEEDS_CLARIFICATION = "needs_clarification"
    NEEDS_CONFIRMATION = "needs_confirmation"
    WAITING_APPROVAL = "waiting_approval"
    BLOCKED = "blocked"
    FAILED = "failed"


@dataclass(frozen=True)
class ConversationTurn:
    """提供给 Agent 的一条历史消息；只包含回答所需内容，不包含内部备注。"""

    role: Literal["user", "assistant"]
    content: str
    sequence_no: int


@dataclass(frozen=True)
class MemoryFact:
    """一条受控长期记忆，只保存允许的用户偏好而不冒充业务事实。"""

    key: str
    value: str
    verified: bool
    source_conversation_id: str | None = None


@dataclass(frozen=True)
class AgentRequest:
    """传给 Agent 的请求；身份和确认信息来自可信 API，不来自提示词。"""

    customer_id: str
    message: str
    identity_verified: bool = False
    customer_confirmed: bool = False
    order_id: str | None = None
    ticket_id: str | None = None
    conversation_id: str | None = None
    history: tuple[ConversationTurn, ...] = ()
    memories: tuple[MemoryFact, ...] = ()
    retrieval_query: str | None = None

    def __post_init__(self) -> None:
        """拒绝空身份、空问题和超过上下文预算的超长输入。"""

        if not self.customer_id.strip() or not self.message.strip():
            raise ValueError("customer_id and message are required")
        if len(self.message) > 4_000:
            raise ValueError("message exceeds 4000 characters")
        if len(self.history) > 12:
            raise ValueError("history exceeds 12 messages")
        if any(not item.content.strip() or len(item.content) > 1_000 for item in self.history):
            raise ValueError("history contains an invalid message")
        if len(self.memories) > 10:
            raise ValueError("memories exceed 10 items")

    @property
    def effective_retrieval_query(self) -> str:
        """优先使用经过历史上下文化的检索问题，同时保留原始用户消息。"""

        return self.retrieval_query or self.message


class TriageDecision(BaseModel):
    """分诊 Agent 的结构化输出：意图、风险、专家和置信度。"""

    # extra="forbid" 会拒绝 schema 之外的字段，防止模型偷偷夹带指令。
    model_config = ConfigDict(extra="forbid")

    intent: Intent
    risk: RiskLevel
    specialist: Specialist
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=300)


class ClarificationDecision(BaseModel):
    """确定性澄清结果：说明缺少什么，以及下一轮只需要询问什么。"""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=300)
    missing_fields: list[str] = Field(min_length=1, max_length=5)
    reason: str = Field(min_length=1, max_length=300)


class PlannedToolCall(BaseModel):
    """Resolver 计划的一次工具调用，name 被 Literal 限制在白名单内。"""

    model_config = ConfigDict(extra="forbid")

    name: Literal[
        "search_knowledge",
        "get_my_order",
        "get_my_ticket",
        "create_ticket",
    ]
    arguments: dict[str, Any] = Field(default_factory=dict)


class ActionProposal(BaseModel):
    """模型提出的订单变更建议；后续仍需可信字段绑定和策略检查。"""

    model_config = ConfigDict(extra="forbid")

    action: ActionType
    order_id: str
    ticket_id: str | None = None
    amount_fen: int | None = Field(default=None, ge=0)
    reason: str = Field(min_length=1, max_length=500)


class ResolverPlan(BaseModel):
    """专家 Agent 的结构化计划，可包含查询工具、动作建议和回答提示。"""

    model_config = ConfigDict(extra="forbid")

    tool_calls: list[PlannedToolCall] = Field(default_factory=list, max_length=6)
    proposed_action: ActionProposal | None = None
    response_hint: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def require_work(self) -> ResolverPlan:
        """拒绝完全空的计划，避免工作流无事可做却假装成功。"""

        if not self.tool_calls and self.proposed_action is None and not self.response_hint.strip():
            raise ValueError("resolver plan must contain a tool call, proposal or response hint")
        return self


class PolicyReview(BaseModel):
    """策略 Agent 的建议性复核；最终批准权仍在确定性工具和人工。"""

    model_config = ConfigDict(extra="forbid")

    recommend_proceed: bool
    reason: str = Field(min_length=1, max_length=500)
    missing_requirements: list[str] = Field(default_factory=list, max_length=5)


class AnswerDraft(BaseModel):
    """回答 Agent 的草稿及其声称引用的证据编号。"""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=4_000)
    cited_evidence_ids: list[str] = Field(default_factory=list, max_length=10)


@dataclass(frozen=True)
class ToolObservation:
    """工具真实执行后的观察记录，是回答和审计的事实来源。"""

    tool_name: str
    success: bool
    data: dict[str, Any]
    arguments: dict[str, Any] = field(default_factory=dict)
    evidence: tuple[EvidenceRef, ...] = ()
    error_code: str | None = None
    message: str = ""
    latency_ms: int = 0


@dataclass(frozen=True)
class TraceEvent:
    """易读的工作流轨迹，说明哪个角色执行了什么步骤。"""

    actor: str
    action: str
    detail: str


@dataclass(frozen=True)
class AgentOutcome:
    """编排模式的统一最终结果，包含回答、证据、轨迹和成本指标。"""

    mode: AgentMode
    status: OutcomeStatus
    answer: str
    intent: Intent
    risk: RiskLevel
    specialist: Specialist
    evidence: tuple[EvidenceRef, ...] = ()
    observations: tuple[ToolObservation, ...] = ()
    trace: tuple[TraceEvent, ...] = ()
    model_calls: int = 0
    tool_calls: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
