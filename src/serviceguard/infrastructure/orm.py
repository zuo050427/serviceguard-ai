"""SQLAlchemy 关系数据库模型。

这些类只描述“数据如何存储以及表之间如何关联”。身份验证、退款审批等业务授权
仍然放在 domain policy 和 application service 中，不能因为数据库允许写入就绕过规则。
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import (
    Enum as SqlEnum,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from serviceguard.domain.enums import (
    ActionType,
    ActorType,
    AgentMode,
    ApprovalStatus,
    ConversationStatus,
    Intent,
    MemoryKey,
    OrderStatus,
    RiskLevel,
    RunStatus,
    TicketStatus,
    ToolCallStatus,
)


def utc_now() -> datetime:
    """统一生成带时区的 UTC 时间，避免服务器时区不同造成混乱。"""

    return datetime.now(UTC)


def new_id() -> str:
    """为没有业务编号的数据生成 UUID 主键。"""

    return str(uuid4())


def enum_column(enum_type):
    """把 StrEnum 以字符串保存，数据库内容更直观且兼容 SQLite。"""

    return SqlEnum(
        enum_type, native_enum=False, values_callable=lambda items: [item.value for item in items]
    )


class Base(DeclarativeBase):
    """所有 ORM 表的共同基类，其 metadata 用于建表和迁移。"""

    pass


class CreatedAtMixin:
    """为表复用 created_at 创建时间字段。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class TimestampMixin(CreatedAtMixin):
    """在创建时间基础上增加自动更新的 updated_at。"""

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class Customer(TimestampMixin, Base):
    """顾客账户；phone_hash 保存哈希值而不保存原始手机号。"""

    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True, index=True)
    phone_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    member_level: Mapped[str] = mapped_column(String(20), nullable=False, default="standard")

    orders: Mapped[list[Order]] = relationship(back_populates="customer")
    devices: Mapped[list[Device]] = relationship(back_populates="customer")
    tickets: Mapped[list[Ticket]] = relationship(back_populates="customer")
    conversations: Mapped[list[Conversation]] = relationship(back_populates="customer")
    memories: Mapped[list[CustomerMemory]] = relationship(back_populates="customer")


class Product(TimestampMixin, Base):
    """商品及其保修月数、价格等基础信息。金额统一用“分”避免浮点误差。"""

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("warranty_months > 0", name="ck_products_warranty_positive"),
        CheckConstraint(
            "price_fen >= 0", name="ck_products_price_nonnegative"
        ),  # 数据库层面约束，保修月份和金额都必须大于0
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    model_code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    warranty_months: Mapped[int] = mapped_column(Integer, nullable=False)
    price_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    order_items: Mapped[list[OrderItem]] = relationship(back_populates="product")
    devices: Mapped[list[Device]] = relationship(back_populates="product")


class Order(TimestampMixin, Base):
    """订单主表，一位顾客可以有多个订单和工单。"""

    __tablename__ = "orders"
    __table_args__ = (CheckConstraint("total_fen >= 0", name="ck_orders_total_nonnegative"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,  # 删除订单时如果客户还有订单拒绝删除
    )
    status: Mapped[OrderStatus] = mapped_column(
        enum_column(OrderStatus), nullable=False, default=OrderStatus.PENDING, index=True
    )
    total_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    customer: Mapped[Customer] = relationship(back_populates="orders")
    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",  # 删除订单就要删掉所有的订单明细
    )
    tickets: Mapped[list[Ticket]] = relationship(back_populates="order")


class OrderItem(CreatedAtMixin, Base):
    """订单明细，连接订单与商品，并冻结下单时的单价。"""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_order_items_quantity_positive"),
        CheckConstraint("unit_price_fen >= 0", name="ck_order_items_price_nonnegative"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,  # 订单没了明显没什么意义
    )
    product_id: Mapped[str] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,  ##商品被删除前必须先处理所有的商品订单
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_fen: Mapped[int] = mapped_column(Integer, nullable=False)

    order: Mapped[Order] = relationship(back_populates="items")
    product: Mapped[Product] = relationship(back_populates="order_items")


class Device(TimestampMixin, Base):
    """顾客实际激活的设备，用序列号关联保修查询。"""

    __tablename__ = "devices"
    __table_args__ = (
        UniqueConstraint("serial_no", name="uq_devices_serial_no"),
    )  # serial_no唯一约束设备序列号只有一个

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,  #
    )  # 双外键设备和顾客还有商品是强关联删除前必须清理
    product_id: Mapped[str] = mapped_column(  #
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,  #
    )
    serial_no: Mapped[str] = mapped_column(String(80), nullable=False)
    activated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )  # 设备激活时间，结合保修时间可以计算保修是否过期

    customer: Mapped[Customer] = relationship(back_populates="devices")
    product: Mapped[Product] = relationship(back_populates="devices")


class Ticket(TimestampMixin, Base):
    """客服工单，记录意图、风险、状态以及关联订单。"""

    __tablename__ = "tickets"
    __table_args__ = (Index("ix_tickets_customer_status", "customer_id", "status"),)  # 联合索引

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    order_id: Mapped[str | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"),
        index=True,  # 工单和订单的联系，工单不能被删但是订单可能被误删SET NULL订单没了但是工单还在
    )
    intent: Mapped[Intent] = mapped_column(
        enum_column(Intent), nullable=False, index=True
    )  # llm意图识别的结果类似与工单里面的类型分类
    risk: Mapped[RiskLevel] = mapped_column(enum_column(RiskLevel), nullable=False)  # 风险等级
    status: Mapped[TicketStatus] = mapped_column(  # 工单的状态
        enum_column(TicketStatus), nullable=False, default=TicketStatus.NEW, index=True
    )
    subject: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    assigned_to: Mapped[str | None] = mapped_column(String(80))  # 分配给哪个

    customer: Mapped[Customer] = relationship(back_populates="tickets")
    order: Mapped[Order | None] = relationship(back_populates="tickets")
    messages: Mapped[list[TicketMessage]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan"
    )
    approvals: Mapped[list[Approval]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan"
    )
    runs: Mapped[list[AgentRun]] = relationship(back_populates="ticket")
    conversations: Mapped[list[Conversation]] = relationship(back_populates="ticket")


class Conversation(TimestampMixin, Base):
    """顾客与客服系统的一段连续会话，可在创建正式工单之前独立存在。"""

    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_customer_status", "customer_id", "status"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # 会话可能在后续升级为工单；工单删除时仍保留原始会话，所以使用 SET NULL。
    ticket_id: Mapped[str | None] = mapped_column(
        ForeignKey("tickets.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[ConversationStatus] = mapped_column(
        enum_column(ConversationStatus),
        nullable=False,
        default=ConversationStatus.ACTIVE,
        index=True,
    )
    # 最后一条消息时间单独保存，后续列表无需加载全部消息就能按活跃度排序。
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    customer: Mapped[Customer] = relationship(back_populates="conversations")
    ticket: Mapped[Ticket | None] = relationship(back_populates="conversations")
    messages: Mapped[list[ConversationMessage]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="ConversationMessage.sequence_no",
    )


class ConversationMessage(CreatedAtMixin, Base):
    """会话中的一条可见消息；正式工单内部备注仍由 TicketMessage 保存。"""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "sequence_no",
            name="uq_conversation_messages_sequence",
        ),
        CheckConstraint(
            "sequence_no > 0",
            name="ck_conversation_messages_sequence_positive",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    sender_type: Mapped[ActorType] = mapped_column(enum_column(ActorType), nullable=False)
    sender_id: Mapped[str | None] = mapped_column(String(80))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # AI 回答可以关联到产生它的运行；顾客消息没有 run_id。
    run_id: Mapped[str | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL"), index=True
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    run: Mapped[AgentRun | None] = relationship(back_populates="conversation_messages")


class CustomerMemory(TimestampMixin, Base):
    """经过白名单限制的长期用户偏好；业务事实仍必须实时查询业务表。"""

    __tablename__ = "customer_memories"
    __table_args__ = (
        UniqueConstraint("customer_id", "key", name="uq_customer_memories_key"),
        Index("ix_customer_memories_customer_expires", "customer_id", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[MemoryKey] = mapped_column(enum_column(MemoryKey), nullable=False)
    value: Mapped[str] = mapped_column(String(200), nullable=False)
    # verified=True 仅表示偏好由用户明确表达，不代表订单或付款等业务事实。
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source_conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    customer: Mapped[Customer] = relationship(back_populates="memories")
    source_conversation: Mapped[Conversation | None] = relationship()


class TicketMessage(CreatedAtMixin, Base):
    """工单对话消息；internal=True 表示仅客服内部可见。"""

    __tablename__ = "ticket_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender_type: Mapped[ActorType] = mapped_column(
        enum_column(ActorType), nullable=False
    )  # 区分消息的来源
    sender_id: Mapped[str | None] = mapped_column(String(80))  # 谁发的消息
    content: Mapped[str] = mapped_column(Text, nullable=False)
    internal: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )  # 客服内部的消息，true就是内部可见f就是给顾客看

    ticket: Mapped[Ticket] = relationship(back_populates="messages")


class Approval(TimestampMixin, Base):
    """高风险动作的人工审批记录，保存申请和审核双方的理由。"""

    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action_type: Mapped[ActionType] = mapped_column(enum_column(ActionType), nullable=False)
    status: Mapped[ApprovalStatus] = mapped_column(
        enum_column(ApprovalStatus), nullable=False, default=ApprovalStatus.PENDING, index=True
    )
    requested_by_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        index=True,  # 记录是哪条agent发起的审批
    )
    request_reason: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer_id: Mapped[str | None] = mapped_column(String(80))  # 审批人id
    review_reason: Mapped[str | None] = mapped_column(Text)  # 拒绝必须写理由
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    ticket: Mapped[Ticket] = relationship(back_populates="approvals")


class AuditLog(CreatedAtMixin, Base):
    """不可省略的操作审计，记录实体变更前后内容及原因。"""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_entity", "entity_type", "entity_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    actor_type: Mapped[ActorType] = mapped_column(enum_column(ActorType), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(80))
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)  #
    entity_id: Mapped[str] = mapped_column(
        String(80), nullable=False
    )  # 通用外键模式不需要为每个实体建单独的审计表
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)  #
    after_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON
    )  # 存json变更前后的完整快照方便llm直接读完上下文
    reason: Mapped[str] = mapped_column(Text, nullable=False)


# 只存created_at，审计日志一旦写入就不允许被修改


class AgentRun(CreatedAtMixin, Base):
    """一次 Agent 执行的主记录，聚合模式、成本、耗时和错误。"""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint("input_tokens >= 0", name="ck_agent_runs_input_tokens_nonnegative"),
        CheckConstraint("output_tokens >= 0", name="ck_agent_runs_output_tokens_nonnegative"),
        CheckConstraint("latency_ms >= 0", name="ck_agent_runs_latency_nonnegative"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    ticket_id: Mapped[str | None] = mapped_column(
        ForeignKey("tickets.id", ondelete="SET NULL"), index=True
    )
    mode: Mapped[AgentMode] = mapped_column(
        enum_column(AgentMode), nullable=False, index=True
    )  # 带索引方便按模式统计
    model: Mapped[str] = mapped_column(String(100), nullable=False)  # 实际调用的模型
    status: Mapped[RunStatus] = mapped_column(
        enum_column(RunStatus), nullable=False, default=RunStatus.RUNNING, index=True
    )
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_rmb: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=Decimal("0"))
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    ticket: Mapped[Ticket | None] = relationship(back_populates="runs")
    tool_calls: Mapped[list[ToolCall]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    evidence: Mapped[list[EvidenceRecord]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    conversation_messages: Mapped[list[ConversationMessage]] = relationship(back_populates="run")


class ToolCall(CreatedAtMixin, Base):
    """Agent 运行中的单次工具调用，用序号还原完整执行轨迹。"""

    __tablename__ = "tool_calls"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence_no", name="uq_tool_calls_run_sequence"),
        CheckConstraint("sequence_no > 0", name="ck_tool_calls_sequence_positive"),
        CheckConstraint("latency_ms >= 0", name="ck_tool_calls_latency_nonnegative"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_no: Mapped[int] = mapped_column(
        Integer, nullable=False
    )  # 联合唯一约束记录agent在一次运行中第几步调用了工具
    tool_name: Mapped[str] = mapped_column(String(100), nullable=False)
    arguments_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)  #
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # 参数结果都存json
    status: Mapped[ToolCallStatus] = mapped_column(enum_column(ToolCallStatus), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)

    run: Mapped[AgentRun] = relationship(back_populates="tool_calls")


class EvidenceRecord(CreatedAtMixin, Base):
    """Agent 最终采用的证据；联合唯一约束可避免同一来源重复入库。"""

    __tablename__ = "evidence_refs"
    __table_args__ = (
        UniqueConstraint("run_id", "source_type", "source_id", name="uq_evidence_run_source"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)  #
    source_id: Mapped[str] = mapped_column(String(120), nullable=False)  # 证据来源
    excerpt: Mapped[str] = mapped_column(Text, nullable=False)  # 证据原文摘要

    run: Mapped[AgentRun] = relationship(back_populates="evidence")
