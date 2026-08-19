"""数据库集成测试：在临时 SQLite 中验证关系、事务、越权保护、审批和运行审计。"""

import sys
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.application.support_service import AuthorizationError, SupportService
from serviceguard.domain.enums import (
    ActionType,
    ActorType,
    AgentMode,
    ApprovalStatus,
    ConversationStatus,
    Intent,
    RiskLevel,
    RunStatus,
    TicketStatus,
    ToolCallStatus,
)
from serviceguard.domain.ticket_workflow import InvalidTicketTransition
from serviceguard.infrastructure.database import Database
from serviceguard.infrastructure.orm import (
    AuditLog,
    Conversation,
    ConversationMessage,
    Customer,
    Ticket,
)
from serviceguard.infrastructure.repositories import (
    AgentRunRepository,
    AuditRepository,
    ConversationRepository,
)
from serviceguard.infrastructure.seed import seed_demo_data


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        database_path = Path(self.temp_dir.name) / "serviceguard-test.db"
        self.database = Database(f"sqlite:///{database_path.as_posix()}")
        self.database.create_schema()
        with self.database.session() as session:
            seed_demo_data(session)

    def tearDown(self) -> None:
        self.database.dispose()
        self.temp_dir.cleanup()

    def test_sqlite_foreign_keys_are_enabled(self) -> None:
        with self.database.engine.connect() as connection:
            enabled = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()

        self.assertEqual(enabled, 1)

    def test_seed_is_idempotent(self) -> None:
        with self.database.session() as session:
            summary = seed_demo_data(session)

        self.assertFalse(summary.created)
        self.assertEqual(summary.customers, 5)
        self.assertEqual(summary.products, 8)
        self.assertEqual(summary.orders, 20)
        self.assertEqual(summary.devices, 10)
        self.assertEqual(summary.tickets, 3)

    def test_customer_cannot_read_another_customers_order(self) -> None:
        with self.database.session() as session:
            service = SupportService(session)
            own_order = service.get_customer_order(customer_id="cust-001", order_id="order-001")
            self.assertEqual(own_order.customer_id, "cust-001")
            with self.assertRaises(AuthorizationError):
                service.get_customer_order(customer_id="cust-002", order_id="order-001")

    def test_ticket_creation_records_message_and_audit(self) -> None:
        with self.database.session() as session:
            service = SupportService(session)
            ticket = service.create_ticket(
                customer_id="cust-001",
                order_id="order-001",
                intent=Intent.CANCEL_ORDER,
                risk=RiskLevel.MEDIUM,
                subject="取消订单",
                description="我需要取消这个待处理订单。",
            )
            audits = AuditRepository(session).list_for_entity("ticket", ticket.id)

            self.assertEqual(ticket.status, TicketStatus.NEW)
            self.assertEqual(len(ticket.messages), 1)
            self.assertEqual(len(audits), 1)
            self.assertEqual(audits[0].action, "ticket.created")

    def test_illegal_ticket_transition_is_rejected(self) -> None:
        with self.database.session() as session:
            service = SupportService(session)
            ticket = service.create_ticket(
                customer_id="cust-001",
                intent=Intent.TROUBLESHOOT,
                risk=RiskLevel.LOW,
                subject="设备异常",
                description="设备无法开机。",
            )
            with self.assertRaises(InvalidTicketTransition):
                service.transition_ticket(
                    ticket_id=ticket.id,
                    target=TicketStatus.RESOLVED,
                    actor_type=ActorType.AI_AGENT,
                    actor_id="triage-agent",
                    reason="attempted to skip triage",
                )

    def test_high_risk_approval_requires_human_and_is_audited(self) -> None:
        with self.database.session() as session:
            service = SupportService(session)
            approval = service.request_approval(
                ticket_id="ticket-003",
                action_type=ActionType.REFUND,
                request_reason="运输损坏证据与退款政策相符",
            )
            ticket = session.get(Ticket, "ticket-003")
            self.assertEqual(ticket.status, TicketStatus.WAITING_APPROVAL)
            self.assertEqual(approval.status, ApprovalStatus.PENDING)

            service.review_approval(
                approval_id=approval.id,
                approved=True,
                reviewer_id="human-agent-001",
                review_reason="照片和物流记录均已核验",
            )

            self.assertEqual(approval.status, ApprovalStatus.APPROVED)
            self.assertEqual(approval.reviewer_id, "human-agent-001")
            self.assertEqual(ticket.status, TicketStatus.IN_PROGRESS)
            ticket_audits = AuditRepository(session).list_for_entity("ticket", ticket.id)
            self.assertEqual(
                [item.action for item in ticket_audits],
                [
                    "approval.requested",
                    "ticket.approval_reviewed",
                ],
            )

    def test_approval_cannot_be_decided_twice(self) -> None:
        with self.database.session() as session:
            service = SupportService(session)
            approval = service.request_approval(
                ticket_id="ticket-003",
                action_type=ActionType.REPLACEMENT,
                request_reason="设备到货即损坏",
            )
            service.review_approval(
                approval_id=approval.id,
                approved=False,
                reviewer_id="human-agent-002",
                review_reason="缺少设备序列号照片",
            )
            with self.assertRaises(ValueError):
                service.review_approval(
                    approval_id=approval.id,
                    approved=True,
                    reviewer_id="human-agent-003",
                    review_reason="重复审核不应成功",
                )

    def test_agent_run_preserves_tools_evidence_and_metrics(self) -> None:
        with self.database.session() as session:
            repository = AgentRunRepository(session)
            run = repository.start(
                mode=AgentMode.SINGLE_AGENT,
                model="offline-fake",
                ticket_id="ticket-002",
            )
            repository.add_tool_call(
                run,
                sequence_no=1,
                tool_name="get_order",
                arguments={"order_id": "order-003"},
                result={"status": "shipped"},
                status=ToolCallStatus.SUCCEEDED,
                latency_ms=12,
            )
            repository.add_evidence(
                run,
                source_type="order",
                source_id="order-003",
                excerpt="status=shipped",
            )
            repository.finish(
                run,
                status=RunStatus.SUCCEEDED,
                input_tokens=100,
                output_tokens=50,
                cost_rmb=Decimal("0.001234"),
                latency_ms=250,
            )

            self.assertEqual(run.status, RunStatus.SUCCEEDED)
            self.assertEqual(len(run.tool_calls), 1)
            self.assertEqual(len(run.evidence), 1)
            self.assertEqual(run.cost_rmb, Decimal("0.001234"))

    def test_conversation_preserves_ordered_messages_and_run_source(self) -> None:
        """会话可以独立保存多轮消息，AI 消息还能追溯到对应运行。"""

        with self.database.session() as session:
            run_repository = AgentRunRepository(session)
            run = run_repository.start(
                mode=AgentMode.SINGLE_AGENT,
                model="offline-fake",
                ticket_id="ticket-002",
            )
            conversation = Conversation(
                customer_id="cust-003",
                ticket_id="ticket-002",
            )
            conversation.messages.extend(
                [
                    ConversationMessage(
                        sequence_no=1,
                        sender_type=ActorType.CUSTOMER,
                        sender_id="cust-003",
                        content="我的订单到哪里了？",
                    ),
                    ConversationMessage(
                        sequence_no=2,
                        sender_type=ActorType.AI_AGENT,
                        sender_id="single-agent",
                        content="我来查询这笔订单。",
                        run=run,
                    ),
                ]
            )
            session.add(conversation)
            session.flush()
            conversation_id = conversation.id

            self.assertEqual(conversation.status, ConversationStatus.ACTIVE)
            self.assertEqual(conversation.customer.id, "cust-003")
            self.assertEqual(conversation.ticket.id, "ticket-002")
            self.assertEqual(run.conversation_messages[0].content, "我来查询这笔订单。")

        with self.database.session() as session:
            conversation = session.get(Conversation, conversation_id)

            self.assertIsNotNone(conversation)
            self.assertEqual(
                [message.sequence_no for message in conversation.messages],
                [1, 2],
            )
            self.assertIsNone(conversation.messages[0].run_id)
            self.assertIsNotNone(conversation.messages[1].run_id)

            # 删除会话时只级联删除它的消息，不删除关联工单或 Agent 运行。
            session.delete(conversation)

        with self.database.session() as session:
            message_count = session.scalar(select(func.count()).select_from(ConversationMessage))
            self.assertEqual(message_count, 0)
            self.assertIsNotNone(session.get(Ticket, "ticket-002"))

    def test_conversation_repository_enforces_boundary_order_and_lifecycle(self) -> None:
        """仓储层阻断跨顾客访问，并统一维护消息顺序和关闭状态。"""

        with self.database.session() as session:
            repository = ConversationRepository(session)
            conversation = repository.create(customer_id="cust-001")
            first = repository.append_message(
                conversation,
                sender_type=ActorType.CUSTOMER,
                sender_id="cust-001",
                content="我想查询订单。",
            )
            second = repository.append_message(
                conversation,
                sender_type=ActorType.AI_AGENT,
                sender_id="single-agent",
                content="请告诉我订单号。",
            )

            self.assertEqual((first.sequence_no, second.sequence_no), (1, 2))
            self.assertEqual(conversation.last_message_at, second.created_at)
            self.assertIsNotNone(repository.get_for_customer(conversation.id, "cust-001"))
            self.assertIsNone(repository.get_for_customer(conversation.id, "cust-002"))
            self.assertEqual(
                [item.id for item in repository.list_for_customer("cust-001")],
                [conversation.id],
            )
            self.assertEqual(repository.list_for_customer("cust-002"), [])

            with self.assertRaises(ValueError):
                repository.attach_ticket(conversation, ticket_id="ticket-002")
            repository.attach_ticket(conversation, ticket_id="ticket-001")
            self.assertEqual(conversation.ticket_id, "ticket-001")

            repository.close(conversation)
            self.assertEqual(conversation.status, ConversationStatus.CLOSED)
            self.assertIsNotNone(conversation.closed_at)
            with self.assertRaises(ValueError):
                repository.append_message(
                    conversation,
                    sender_type=ActorType.CUSTOMER,
                    sender_id="cust-001",
                    content="关闭后不应继续写入。",
                )
            with self.assertRaises(ValueError):
                repository.close(conversation)

            conversation_id = conversation.id

        with self.database.session() as session:
            conversation = ConversationRepository(session).get_for_customer(
                conversation_id,
                "cust-001",
            )

            self.assertIsNotNone(conversation)
            self.assertEqual(
                [message.sequence_no for message in conversation.messages],
                [1, 2],
            )

    def test_failed_transaction_is_rolled_back(self) -> None:
        try:
            with self.database.session() as session:
                session.add(
                    Customer(
                        id="rollback-customer",
                        name="不应保存",
                        email="rollback@example.test",
                        phone_hash="rollback-hash",
                    )
                )
                raise RuntimeError("force rollback")
        except RuntimeError:
            pass

        with self.database.session() as session:
            self.assertIsNone(session.get(Customer, "rollback-customer"))
            audit_count = session.scalar(select(func.count()).select_from(AuditLog))
            self.assertEqual(audit_count, 0)


if __name__ == "__main__":
    unittest.main()
