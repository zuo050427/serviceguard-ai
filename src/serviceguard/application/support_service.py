"""组合 Repository 完成客服业务用例，并把相关写操作放在同一事务中。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from serviceguard.domain.enums import (
    ActionType,
    ActorType,
    ApprovalStatus,
    Intent,
    RiskLevel,
    TicketStatus,
)
from serviceguard.infrastructure.orm import Approval, Order, Ticket
from serviceguard.infrastructure.repositories import (
    ApprovalRepository,
    AuditRepository,
    CustomerRepository,
    OrderRepository,
    TicketRepository,
)


class NotFoundError(LookupError):
    """请求的业务对象不存在。"""

    pass


class AuthorizationError(PermissionError):
    """对象可能存在，但当前顾客无权访问；对外不泄露具体原因。"""

    pass


class SupportService:
    """客服业务编排层，供 API 和 Agent 工具共同调用。"""

    def __init__(self, session: Session) -> None:
        """让所有 Repository 共享同一 Session，从而共享同一事务。"""

        self.session = session
        self.customers = CustomerRepository(session)
        self.orders = OrderRepository(session)
        self.tickets = TicketRepository(session)
        self.approvals = ApprovalRepository(session)
        self.audits = AuditRepository(session)

    def get_customer_order(self, *, customer_id: str, order_id: str) -> Order:
        """读取顾客自己的订单，不区分“订单不存在”和“订单属于别人”。"""

        if self.customers.get(customer_id) is None:
            raise NotFoundError("客户不存在")
        order = self.orders.get_for_customer(order_id, customer_id)
        # 统一提示可以防止攻击者根据不同错误判断别人的订单是否存在。
        if order is None:
            raise AuthorizationError("订单对此客户不可用")
        return order

    def create_ticket(
        self,
        *,
        customer_id: str,
        intent: Intent,
        risk: RiskLevel,
        subject: str,
        description: str,
        order_id: str | None = None,
        actor_type: ActorType = ActorType.CUSTOMER,
        actor_id: str | None = None,
    ) -> Ticket:
        """校验顾客和关联订单后创建工单、首条消息与审计日志。"""

        if self.customers.get(customer_id) is None:
            raise NotFoundError("客户不存在")
        if order_id is not None and self.orders.get_for_customer(order_id, customer_id) is None:
            raise AuthorizationError("工单不能关联其他客户的订单")
        if not subject.strip() or not description.strip():
            raise ValueError("主题和描述为必填项")

        # 以下三次写入共用 Session；任何一步失败，外层事务都会整体回滚。
        ticket = self.tickets.create(  # 创建第一条工单
            customer_id=customer_id,
            order_id=order_id,
            intent=intent,
            risk=risk,
            subject=subject,
            description=description,
        )
        self.tickets.add_message(  # 工单的每一次交流
            ticket,
            sender_type=actor_type,
            sender_id=actor_id or customer_id,
            content=description,
        )
        self.audits.record(  # 保存审计记录谁创建了他，创建原因，以及创建后状态和意图
            actor_type=actor_type,
            actor_id=actor_id or customer_id,
            entity_type="ticket",
            entity_id=ticket.id,
            action="ticket.created",
            reason="客服请求已创建",
            after={"status": ticket.status.value, "intent": ticket.intent.value},
        )
        return ticket

    def transition_ticket(
        self,
        *,
        ticket_id: str,
        target: TicketStatus,
        actor_type: ActorType,
        actor_id: str,
        reason: str,
    ) -> Ticket:
        """通过状态机变更工单状态，并同时留下变更前后的审计记录。"""

        ticket = self.tickets.get(ticket_id)
        if ticket is None:
            raise NotFoundError("工单不存在")
        if not reason.strip():
            raise ValueError("状态流转原因为必填项")
        previous = self.tickets.transition(ticket, target)
        self.audits.record(
            actor_type=actor_type,
            actor_id=actor_id,
            entity_type="ticket",
            entity_id=ticket.id,
            action="ticket.status_changed",
            reason=reason,
            before={"status": previous.value},
            after={"status": target.value},
        )
        return ticket

    def request_approval(
        self,
        *,
        ticket_id: str,
        action_type: ActionType,
        request_reason: str,
        requested_by_run_id: str | None = None,
    ) -> Approval:
        """把退款或换货放入人工审批队列，并将工单改为等待审批。"""

        # 普通动作不应滥用审批队列；高风险动作范围在这里再次收紧。
        if action_type not in {ActionType.REFUND, ActionType.REPLACEMENT}:
            raise ValueError("仅高风险操作可使用人工审批队列")
        ticket = self.tickets.get(ticket_id)
        if ticket is None:
            raise NotFoundError("工单不存在")
        if ticket.status not in {TicketStatus.TRIAGED, TicketStatus.IN_PROGRESS}:
            raise ValueError("工单必须先完成分诊或处于处理中才能提交审批")
        if not request_reason.strip():
            raise ValueError("审批请求原因为必填项")

        # 先流转工单，再创建审批；同一事务保证它们要么都成功、要么都失败。
        previous = self.tickets.transition(ticket, TicketStatus.WAITING_APPROVAL)
        approval = self.approvals.request(
            ticket_id=ticket.id,
            action_type=action_type,
            request_reason=request_reason,
            requested_by_run_id=requested_by_run_id,
        )
        self.audits.record(
            actor_type=ActorType.AI_AGENT if requested_by_run_id else ActorType.SYSTEM,
            actor_id=requested_by_run_id,
            entity_type="ticket",
            entity_id=ticket.id,
            action="approval.requested",
            reason=request_reason,
            before={"status": previous.value},
            after={
                "status": TicketStatus.WAITING_APPROVAL.value,
                "approval_id": approval.id,
                "action_type": action_type.value,
            },
        )
        return approval

    def review_approval(
        self,
        *,
        approval_id: str,
        approved: bool,
        reviewer_id: str,
        review_reason: str,
    ) -> Approval:
        """人工审核一条待审批记录，并让工单回到处理中。"""

        approval = self.session.get(Approval, approval_id)
        if approval is None:
            raise NotFoundError("审批记录不存在")
        ticket = self.tickets.get(approval.ticket_id)
        if ticket is None:
            raise NotFoundError("工单不存在")
        if ticket.status is not TicketStatus.WAITING_APPROVAL:
            raise ValueError("工单当前不在等待审批状态")

        # 审批结论和工单状态变化分别记录审计，便于追责和还原现场。
        self.approvals.decide(
            approval,
            approved=approved,
            reviewer_id=reviewer_id,
            review_reason=review_reason,
        )
        previous = self.tickets.transition(ticket, TicketStatus.IN_PROGRESS)
        self.audits.record(
            actor_type=ActorType.HUMAN_AGENT,
            actor_id=reviewer_id,
            entity_type="approval",
            entity_id=approval.id,
            action=(
                "approval.approved"
                if approval.status is ApprovalStatus.APPROVED
                else "approval.rejected"
            ),
            reason=review_reason,
            before={"status": ApprovalStatus.PENDING.value},
            after={"status": approval.status.value},
        )
        self.audits.record(
            actor_type=ActorType.HUMAN_AGENT,
            actor_id=reviewer_id,
            entity_type="ticket",
            entity_id=ticket.id,
            action="ticket.approval_reviewed",
            reason=review_reason,
            before={"status": previous.value},
            after={"status": TicketStatus.IN_PROGRESS.value},
        )
        return approval
