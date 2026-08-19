"""封装数据库读写的 Repository，并默认按当前顾客限制私有数据范围。

上层服务不直接拼 SQL，而是调用这里语义明确的方法。这样既方便测试，也能把
``order_id + customer_id`` 这样的防越权条件固定下来，减少漏写权限条件的风险。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from serviceguard.domain.enums import (
    ActionType,
    ActorType,
    AgentMode,
    ApprovalStatus,
    ConversationStatus,
    Intent,
    MemoryKey,
    RiskLevel,
    RunStatus,
    TicketStatus,
    ToolCallStatus,
)
from serviceguard.domain.ticket_workflow import require_transition
from serviceguard.infrastructure.orm import (
    AgentRun,
    Approval,
    AuditLog,
    Conversation,
    ConversationMessage,
    Customer,
    CustomerMemory,
    EvidenceRecord,
    Order,
    Ticket,
    TicketMessage,
    ToolCall,
    utc_now,
)


class CustomerRepository:
    """顾客数据的查询入口。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务的 Session。"""

        self.session = session  # 保证同一个请求里面所有的repository共享一个session事务统一

    def get(self, customer_id: str) -> Customer | None:
        """按主键查询顾客；不存在时返回 None。"""

        return self.session.get(Customer, customer_id)

    def list(self) -> list[Customer]:
        """按稳定顺序返回顾客列表，供后台页面使用。"""

        return list(self.session.scalars(select(Customer).order_by(Customer.id)))


class OrderRepository:
    """订单查询入口，面向顾客的方法始终带 customer_id。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务的 Session。"""

        self.session = session

    def get_for_customer(self, order_id: str, customer_id: str) -> Order | None:
        """同时匹配订单号与所属顾客，从数据访问层阻断跨顾客查询。"""

        return self.session.scalar(
            select(Order).where(Order.id == order_id, Order.customer_id == customer_id)
        )

    def list_for_customer(self, customer_id: str) -> list[Order]:
        """只返回当前顾客的订单，最近创建的排在前面。"""

        return list(
            self.session.scalars(
                select(Order)
                .where(Order.customer_id == customer_id)
                .order_by(Order.created_at.desc())
            )
        )


class TicketRepository:
    """负责工单创建、查询、状态流转和消息追加。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务的 Session。"""

        self.session = session

    def create(
        self,
        *,
        customer_id: str,
        intent: Intent,
        risk: RiskLevel,
        subject: str,
        description: str,
        order_id: str | None = None,
    ) -> Ticket:
        """创建 NEW 状态工单并 flush，以便当前事务立即取得主键。"""

        ticket = Ticket(
            customer_id=customer_id,
            order_id=order_id,
            intent=intent,
            risk=risk,
            status=TicketStatus.NEW,
            subject=subject,
            description=description,
        )
        self.session.add(ticket)
        self.session.flush()
        return ticket

    def get(self, ticket_id: str) -> Ticket | None:
        """后台按主键查询任意工单；顾客侧应使用 get_for_customer。"""

        return self.session.get(Ticket, ticket_id)

    def get_for_customer(self, ticket_id: str, customer_id: str) -> Ticket | None:
        """查询属于指定顾客的工单，防止越权读取。"""

        return self.session.scalar(
            select(Ticket).where(Ticket.id == ticket_id, Ticket.customer_id == customer_id)
        )

    def list(self, *, status: TicketStatus | None = None, limit: int = 100) -> list[Ticket]:
        """后台分页前的简化列表查询，可选按状态过滤。"""

        statement = select(Ticket)
        if status is not None:
            statement = statement.where(Ticket.status == status)
        return list(
            self.session.scalars(
                statement.order_by(Ticket.updated_at.desc(), Ticket.id).limit(limit)
            )
        )

    def transition(self, ticket: Ticket, target: TicketStatus) -> TicketStatus:
        """先通过领域状态机校验，再修改状态并返回旧值供审计使用。"""

        require_transition(ticket.status, target)
        previous = ticket.status
        ticket.status = target
        self.session.flush()
        return previous

    def add_message(
        self,
        ticket: Ticket,
        *,
        sender_type: ActorType,
        sender_id: str | None,
        content: str,
        internal: bool = False,
    ) -> TicketMessage:
        """向工单追加顾客、人工客服、AI 或系统消息。"""

        message = TicketMessage(
            ticket_id=ticket.id,
            sender_type=sender_type,
            sender_id=sender_id,
            content=content,
            internal=internal,
        )
        self.session.add(message)
        self.session.flush()
        return message


class ConversationRepository:
    """保存顾客多轮会话，并在仓储层固定顾客隔离和消息顺序规则。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务，让会话消息和后续业务操作可以统一提交或回滚。"""

        self.session = session

    def create(
        self,
        *,
        customer_id: str,
        ticket_id: str | None = None,
    ) -> Conversation:
        """创建 ACTIVE 会话；关联工单时必须确认工单属于同一顾客。"""

        if ticket_id is not None:
            self._require_customer_ticket(ticket_id=ticket_id, customer_id=customer_id)
        conversation = Conversation(
            customer_id=customer_id,
            ticket_id=ticket_id,
            status=ConversationStatus.ACTIVE,
        )
        self.session.add(conversation)
        self.session.flush()
        return conversation

    def get_for_customer(
        self,
        conversation_id: str,
        customer_id: str,
    ) -> Conversation | None:
        """同时匹配会话和所属顾客，并预加载消息，阻断跨顾客读取。"""

        return self.session.scalar(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(
                Conversation.id == conversation_id,
                Conversation.customer_id == customer_id,
            )
        )

    def list_for_customer(
        self,
        customer_id: str,
        *,
        status: ConversationStatus | None = None,
        limit: int = 50,
    ) -> list[Conversation]:
        """列出当前顾客的会话，可按状态过滤并限制最大返回数量。"""

        if limit <= 0:
            raise ValueError("limit must be positive")
        statement = select(Conversation).where(Conversation.customer_id == customer_id)
        if status is not None:
            statement = statement.where(Conversation.status == status)
        return list(
            self.session.scalars(
                statement.order_by(
                    Conversation.last_message_at.desc(),
                    Conversation.created_at.desc(),
                    Conversation.id,
                ).limit(limit)
            )
        )

    def append_message(
        self,
        conversation: Conversation,
        *,
        sender_type: ActorType,
        sender_id: str | None,
        content: str,
        run_id: str | None = None,
    ) -> ConversationMessage:
        """向未关闭会话追加一条消息，并自动生成当前会话内的顺序号。"""

        if conversation.status is ConversationStatus.CLOSED:
            raise ValueError("cannot append message to a closed conversation")
        if not content.strip():
            raise ValueError("conversation message cannot be blank")

        last_sequence = self.session.scalar(
            select(func.max(ConversationMessage.sequence_no)).where(
                ConversationMessage.conversation_id == conversation.id
            )
        )
        message_time = utc_now()
        message = ConversationMessage(
            conversation_id=conversation.id,
            sequence_no=(last_sequence or 0) + 1,
            sender_type=sender_type,
            sender_id=sender_id,
            content=content,
            run_id=run_id,
            created_at=message_time,
        )
        self.session.add(message)
        conversation.last_message_at = message_time
        self.session.flush()
        return message

    def attach_ticket(self, conversation: Conversation, *, ticket_id: str) -> None:
        """把会话关联到同一顾客的正式工单，拒绝跨顾客工单。"""

        self._require_customer_ticket(
            ticket_id=ticket_id,
            customer_id=conversation.customer_id,
        )
        conversation.ticket_id = ticket_id
        self.session.flush()

    def close(self, conversation: Conversation) -> None:
        """关闭仍处于 ACTIVE 的会话；关闭后不能继续追加消息。"""

        if conversation.status is ConversationStatus.CLOSED:
            raise ValueError("conversation is already closed")
        conversation.status = ConversationStatus.CLOSED
        conversation.closed_at = utc_now()
        self.session.flush()

    def _require_customer_ticket(self, *, ticket_id: str, customer_id: str) -> Ticket:
        """返回属于当前顾客的工单，不存在或跨顾客时统一拒绝。"""

        ticket = self.session.scalar(
            select(Ticket).where(
                Ticket.id == ticket_id,
                Ticket.customer_id == customer_id,
            )
        )
        if ticket is None:
            raise ValueError("ticket does not belong to customer")
        return ticket


class CustomerMemoryRepository:
    """保存白名单内的长期偏好，并始终按 customer_id 限制读取和删除范围。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务。"""

        self.session = session

    def upsert(
        self,
        *,
        customer_id: str,
        key: MemoryKey,
        value: str,
        source_conversation_id: str | None,
        verified: bool = True,
        expires_at: datetime | None = None,
    ) -> CustomerMemory:
        """同一顾客的同一偏好只保留当前值，更新时仍保留最新来源。"""

        if not value.strip() or len(value) > 200:
            raise ValueError("memory value must contain 1 to 200 characters")
        memory = self.session.scalar(
            select(CustomerMemory).where(
                CustomerMemory.customer_id == customer_id,
                CustomerMemory.key == key,
            )
        )
        if memory is None:
            memory = CustomerMemory(customer_id=customer_id, key=key, value=value.strip())
            self.session.add(memory)
        memory.value = value.strip()
        memory.source_conversation_id = source_conversation_id
        memory.verified = verified
        memory.expires_at = expires_at
        self.session.flush()
        return memory

    def list_active_for_customer(
        self,
        customer_id: str,
        *,
        now: datetime | None = None,
        limit: int = 10,
    ) -> list[CustomerMemory]:
        """只返回当前顾客尚未过期的记忆。"""

        if limit <= 0:
            raise ValueError("limit must be positive")
        current_time = now or utc_now()
        return list(
            self.session.scalars(
                select(CustomerMemory)
                .where(
                    CustomerMemory.customer_id == customer_id,
                    or_(
                        CustomerMemory.expires_at.is_(None),
                        CustomerMemory.expires_at > current_time,
                    ),
                )
                .order_by(CustomerMemory.updated_at.desc(), CustomerMemory.id)
                .limit(limit)
            )
        )

    def delete_for_customer(self, memory_id: str, customer_id: str) -> bool:
        """只删除属于当前顾客的指定记忆；不存在或越权统一返回 False。"""

        memory = self.session.scalar(
            select(CustomerMemory).where(
                CustomerMemory.id == memory_id,
                CustomerMemory.customer_id == customer_id,
            )
        )
        if memory is None:
            return False
        self.session.delete(memory)
        self.session.flush()
        return True


class ApprovalRepository:
    """高风险动作人工审批的持久化入口。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务的 Session。"""

        self.session = session

    def request(
        self,
        *,
        ticket_id: str,
        action_type: ActionType,
        request_reason: str,
        requested_by_run_id: str | None = None,
    ) -> Approval:
        """只创建 PENDING 审批，不在这里自动批准动作。"""

        approval = Approval(
            ticket_id=ticket_id,
            action_type=action_type,
            status=ApprovalStatus.PENDING,
            request_reason=request_reason,
            requested_by_run_id=requested_by_run_id,
        )
        self.session.add(approval)
        self.session.flush()
        return approval

    def list(self, *, status: ApprovalStatus | None = None, limit: int = 100) -> list[Approval]:
        """查询审批队列，默认按申请时间倒序。"""

        statement = select(Approval)
        if status is not None:
            statement = statement.where(Approval.status == status)
        return list(
            self.session.scalars(
                statement.order_by(Approval.created_at.desc(), Approval.id).limit(limit)
            )
        )

    def decide(
        self,
        approval: Approval,
        *,
        approved: bool,
        reviewer_id: str,
        review_reason: str,
        reviewed_at: datetime | None = None,
    ) -> None:
        """由明确的审核人对尚未处理的审批作出一次性决定。"""

        # 已处理审批不能再次覆盖，保证审计历史可信。
        if approval.status is not ApprovalStatus.PENDING:
            raise ValueError("approval has already been decided")
        if not reviewer_id.strip():
            raise ValueError("reviewer_id cannot be empty")
        if not review_reason.strip():
            raise ValueError("review_reason cannot be empty")
        approval.status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
        approval.reviewer_id = reviewer_id
        approval.review_reason = review_reason
        approval.reviewed_at = reviewed_at or utc_now()
        self.session.flush()


class AuditRepository:
    """保存和查询实体操作审计日志。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务的 Session。"""

        self.session = session

    def record(
        self,
        *,
        actor_type: ActorType,
        actor_id: str | None,
        entity_type: str,
        entity_id: str,
        action: str,
        reason: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
    ) -> AuditLog:
        """记录谁因为什么原因对哪个实体做了什么，以及前后状态。"""

        audit = AuditLog(
            actor_type=actor_type,
            actor_id=actor_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            before_json=before,
            after_json=after,
            reason=reason,
        )
        self.session.add(audit)
        self.session.flush()
        return audit

    def list_for_entity(self, entity_type: str, entity_id: str) -> list[AuditLog]:
        """按发生顺序还原单个实体的完整审计轨迹。"""

        return list(
            self.session.scalars(
                select(AuditLog)
                .where(
                    AuditLog.entity_type == entity_type,
                    AuditLog.entity_id == entity_id,
                )
                .order_by(AuditLog.created_at, AuditLog.id)
            )
        )


class AgentRunRepository:
    """保存 Agent 主运行、工具调用和证据记录。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务的 Session。"""

        self.session = session

    def start(self, *, mode: AgentMode, model: str, ticket_id: str | None = None) -> AgentRun:
        """在真正运行前先写入 RUNNING 记录，便于追踪中途失败。"""

        run = AgentRun(ticket_id=ticket_id, mode=mode, model=model, status=RunStatus.RUNNING)
        self.session.add(run)
        self.session.flush()
        return run

    def list(self, *, limit: int = 100) -> list[AgentRun]:
        """返回最近的 Agent 运行，用于仪表盘。"""

        return list(
            self.session.scalars(
                select(AgentRun).order_by(AgentRun.created_at.desc(), AgentRun.id).limit(limit)
            )
        )

    def get_with_details(self, run_id: str) -> AgentRun | None:
        """一次加载运行及其工具轨迹和证据，避免前端产生 N+1 查询。"""

        return self.session.scalar(
            select(AgentRun)
            .options(selectinload(AgentRun.tool_calls), selectinload(AgentRun.evidence))
            .where(AgentRun.id == run_id)
        )

    def finish(
        self,
        run: AgentRun,
        *,
        status: RunStatus,
        input_tokens: int,
        output_tokens: int,
        cost_rmb: Decimal,
        latency_ms: int,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        """将运行从 RUNNING 结束为成功或失败，并保存可比较指标。"""

        if status is RunStatus.RUNNING:
            raise ValueError("finished run cannot keep running status")
        if min(input_tokens, output_tokens, latency_ms) < 0 or cost_rmb < 0:
            raise ValueError("run metrics cannot be negative")
        run.status = status
        run.input_tokens = input_tokens
        run.output_tokens = output_tokens
        run.cost_rmb = cost_rmb
        run.latency_ms = latency_ms
        run.error_json = errors or []
        run.finished_at = utc_now()
        self.session.flush()

    def add_tool_call(
        self,
        run: AgentRun,
        *,
        sequence_no: int,
        tool_name: str,
        arguments: dict[str, Any],
        status: ToolCallStatus,
        result: dict[str, Any] | None = None,
        latency_ms: int = 0,
        error: str | None = None,
    ) -> ToolCall:
        """追加一条有顺序号的工具调用记录。"""

        call = ToolCall(
            run_id=run.id,
            sequence_no=sequence_no,
            tool_name=tool_name,
            arguments_json=arguments,
            result_json=result,
            status=status,
            latency_ms=latency_ms,
            error=error,
        )
        self.session.add(call)
        self.session.flush()
        return call

    def add_evidence(
        self,
        run: AgentRun,
        *,
        source_type: str,
        source_id: str,
        excerpt: str,
    ) -> EvidenceRecord:
        """把最终回答实际使用的证据关联到本次运行。"""

        evidence = EvidenceRecord(
            run_id=run.id,
            source_type=source_type,
            source_id=source_id,
            excerpt=excerpt,
        )
        self.session.add(evidence)
        self.session.flush()
        return evidence
