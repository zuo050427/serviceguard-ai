"""FastAPI 对外的请求和响应契约，隔离 ORM 对象与 HTTP JSON。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from serviceguard.agents.schemas import AgentOutcome, Specialist
from serviceguard.domain.enums import (
    ActionType,
    AgentMode,
    ApprovalStatus,
    ConversationStatus,
    Intent,
    RiskLevel,
    RunStatus,
    TicketStatus,
    ToolCallStatus,
)
from serviceguard.infrastructure.orm import (
    AgentRun,
    Approval,
    Conversation,
    Customer,
    CustomerMemory,
    Ticket,
)


class CustomerView(BaseModel):
    """前端可见的顾客字段，不返回 phone_hash 等内部信息。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    email: str
    member_level: str


class TicketView(BaseModel):
    """工单列表和详情的 JSON 结构。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    customer_id: str
    order_id: str | None
    intent: Intent
    risk: RiskLevel
    status: TicketStatus
    subject: str
    description: str
    assigned_to: str | None
    created_at: datetime
    updated_at: datetime


class ApprovalView(BaseModel):
    """人工审批的 JSON 结构。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    action_type: ActionType
    status: ApprovalStatus
    request_reason: str
    reviewer_id: str | None
    review_reason: str | None
    reviewed_at: datetime | None
    created_at: datetime


class ToolCallView(BaseModel):
    """一次工具调用在运行详情页中的展示结构。"""

    sequence_no: int
    tool_name: str
    arguments: dict[str, Any]
    result: dict[str, Any] | None
    status: ToolCallStatus
    latency_ms: int
    error: str | None


class EvidenceView(BaseModel):
    """一条可展示的证据引用。"""

    source_type: str
    source_id: str
    excerpt: str


class RunView(BaseModel):
    """Agent 运行摘要，不包含较大的轨迹明细。"""

    id: str
    ticket_id: str | None
    mode: AgentMode
    model: str
    status: RunStatus
    input_tokens: int
    output_tokens: int
    cost_rmb: Decimal
    latency_ms: int
    created_at: datetime
    finished_at: datetime | None

    @classmethod
    def from_record(cls, run: AgentRun) -> RunView:
        """利用 from_attributes 从 ORM 属性构造响应模型。"""

        return cls.model_validate(run, from_attributes=True)


class RunDetailView(RunView):
    """在运行摘要上增加错误、工具调用和证据。"""

    errors: list[dict[str, Any]]
    tool_calls: list[ToolCallView]
    evidence: list[EvidenceView]

    @classmethod
    def from_record(cls, run: AgentRun) -> RunDetailView:
        """把 ORM 关系转换为稳定有序的前端结构。"""

        return cls(
            **RunView.from_record(run).model_dump(),
            errors=run.error_json,
            tool_calls=[
                ToolCallView(
                    sequence_no=item.sequence_no,
                    tool_name=item.tool_name,
                    arguments=item.arguments_json,
                    result=item.result_json,
                    status=item.status,
                    latency_ms=item.latency_ms,
                    error=item.error,
                )
                for item in sorted(run.tool_calls, key=lambda item: item.sequence_no)
            ],
            evidence=[
                EvidenceView(
                    source_type=item.source_type,
                    source_id=item.source_id,
                    excerpt=item.excerpt,
                )
                for item in run.evidence
            ],
        )


class ApprovalDecisionRequest(BaseModel):
    """人工审核决定；审核人身份只能来自 reviewer 令牌。"""

    model_config = ConfigDict(extra="forbid")

    approved: bool
    review_reason: str = Field(min_length=2, max_length=1_000)


class DemoLoginRequest(BaseModel):
    """本地演示登录：访问码只用于换取签名会话，之后不再随业务请求发送。"""

    model_config = ConfigDict(extra="forbid")

    customer_id: str = Field(min_length=1, max_length=36)
    access_code: str = Field(min_length=1, max_length=200)


class SessionView(BaseModel):
    """签名会话响应；customer_id 来自服务端签名，不能由聊天请求伪造。"""

    access_token: str
    token_type: str = "bearer"
    customer_id: str


class ReviewerLoginRequest(BaseModel):
    """本地人工审核登录请求。"""

    model_config = ConfigDict(extra="forbid")

    access_code: str = Field(min_length=1, max_length=200)


class ReviewerSessionView(BaseModel):
    """只能用于人工审批接口的短期角色令牌。"""

    access_token: str
    token_type: str = "bearer"
    reviewer_id: str


class ConversationMessageView(BaseModel):
    """会话中的一条按顺序持久化的消息。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    sequence_no: int
    role: str
    content: str
    agent_run_id: str | None
    created_at: datetime


class ConversationView(BaseModel):
    """归属于当前登录顾客的会话详情。"""

    id: str
    customer_id: str
    ticket_id: str | None
    status: ConversationStatus
    created_at: datetime
    updated_at: datetime
    messages: list[ConversationMessageView]

    @classmethod
    def from_record(cls, record: Conversation) -> ConversationView:
        return cls(
            id=record.id,
            customer_id=record.customer_id,
            ticket_id=record.ticket_id,
            status=record.status,
            created_at=record.created_at,
            updated_at=record.updated_at,
            messages=[
                ConversationMessageView(
                    id=item.id,
                    sequence_no=item.sequence_no,
                    role=("user" if item.sender_type.value == "customer" else "assistant"),
                    content=item.content,
                    agent_run_id=item.run_id,
                    created_at=item.created_at,
                )
                for item in sorted(record.messages, key=lambda item: item.sequence_no)
            ],
        )


class MemoryView(BaseModel):
    """允许用户查看和删除的结构化偏好记忆。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    key: str
    value: str
    verified: bool
    source_conversation_id: str | None
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_record(cls, record: CustomerMemory) -> MemoryView:
        return cls.model_validate(record)


class AgentChatRequest(BaseModel):
    """工作台发给 Agent 的请求；Pydantic 在进入业务层前完成基础校验。"""

    model_config = ConfigDict(extra="forbid")

    mode: AgentMode = AgentMode.RULES
    message: str = Field(min_length=1, max_length=4_000)
    customer_confirmed: bool = False
    order_id: str | None = Field(default=None, max_length=36)
    ticket_id: str | None = Field(default=None, max_length=36)
    conversation_id: str | None = Field(default=None, max_length=36)


class TraceView(BaseModel):
    """一条 Agent 流程轨迹。"""

    actor: str
    action: str
    detail: str


class AgentChatResponse(BaseModel):
    """Agent 回答、路由解释、指标、轨迹和证据的完整响应。"""

    run_id: str
    conversation_id: str
    mode: AgentMode
    selected_mode: AgentMode
    routing_reason: str
    status: str
    answer: str
    intent: Intent
    risk: RiskLevel
    specialist: Specialist
    model_calls: int
    api_calls: int
    tool_calls: int
    estimated_model_calls_saved: int
    input_tokens: int
    output_tokens: int
    missing_fields: list[str]
    query_rewritten: bool
    memory_count: int
    trace: list[TraceView]
    evidence: list[EvidenceView]

    @classmethod
    def from_outcome(
        cls,
        run: AgentRun,
        outcome: AgentOutcome,
        *,
        conversation_id: str,
    ) -> AgentChatResponse:
        """合并数据库运行编号与内存编排结果，形成 HTTP 响应。"""

        return cls(
            run_id=run.id,
            conversation_id=conversation_id,
            mode=outcome.mode,
            selected_mode=AgentMode(outcome.metadata.get("selected_mode", outcome.mode.value)),
            routing_reason=str(outcome.metadata.get("routing_reason", "调用方显式指定了执行模式")),
            status=outcome.status.value,
            answer=outcome.answer,
            intent=outcome.intent,
            risk=outcome.risk,
            specialist=outcome.specialist,
            model_calls=outcome.model_calls,
            api_calls=int(outcome.metadata.get("api_calls", outcome.model_calls)),
            tool_calls=outcome.tool_calls,
            estimated_model_calls_saved=int(outcome.metadata.get("estimated_model_calls_saved", 0)),
            input_tokens=int(outcome.metadata.get("input_tokens", 0)),
            output_tokens=int(outcome.metadata.get("output_tokens", 0)),
            missing_fields=list(outcome.metadata.get("missing_fields", [])),
            query_rewritten=bool(outcome.metadata.get("query_rewritten", False)),
            memory_count=int(outcome.metadata.get("memory_count", 0)),
            trace=[TraceView(**vars(item)) for item in outcome.trace],
            evidence=[EvidenceView(**vars(item)) for item in outcome.evidence],
        )


class DashboardSummary(BaseModel):
    """工作台顶部统计卡片所需的聚合数据。"""

    customers: int
    tickets: int
    pending_approvals: int
    runs: int
    llm_enabled: bool
    default_mode: AgentMode


def ticket_views(records: list[Ticket]) -> list[TicketView]:
    """批量把工单 ORM 记录转换为响应模型。"""

    return [TicketView.model_validate(item) for item in records]


def approval_views(records: list[Approval]) -> list[ApprovalView]:
    """批量把审批 ORM 记录转换为响应模型。"""

    return [ApprovalView.model_validate(item) for item in records]


def customer_views(records: list[Customer]) -> list[CustomerView]:
    """批量把顾客 ORM 记录转换为安全的响应模型。"""

    return [CustomerView.model_validate(item) for item in records]
