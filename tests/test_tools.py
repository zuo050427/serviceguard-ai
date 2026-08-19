"""Toolbox 安全测试：证明私有资源隔离、证据白名单和高风险审批不能被模型绕过。"""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.application.tools import (
    SupportToolbox,
    ToolContext,
    ToolErrorCode,
)
from serviceguard.domain.enums import ActionType, Intent, RiskLevel
from serviceguard.domain.models import EvidenceRef
from serviceguard.infrastructure.database import Database
from serviceguard.infrastructure.orm import Approval
from serviceguard.infrastructure.seed import seed_demo_data
from serviceguard.retrieval.models import KnowledgeChunk
from serviceguard.retrieval.service import KnowledgeRetriever


def build_retriever() -> KnowledgeRetriever:
    """构造很小的内存知识库，使工具测试快速且不依赖外部模型。"""

    chunks = [
        KnowledgeChunk(
            id="03_退换货政策.md#chunk-000",
            source="03_退换货政策.md",
            title="退换货政策",
            heading="退款时效",
            text="仓库签收验收后 3-5 个工作日原路退款。",
            index=0,
            total_in_source=1,
        ),
        KnowledgeChunk(
            id="17_故障排查指南.md#chunk-000",
            source="17_故障排查指南.md",
            title="故障排查指南",
            heading="WiFi 连不上",
            text="设备只支持 2.4G WiFi，长按电源键 3 秒重新配网。",
            index=0,
            total_in_source=1,
        ),
    ]
    return KnowledgeRetriever(chunks)


class ToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        database_path = Path(self.temp_dir.name) / "tools-test.db"
        self.database = Database(f"sqlite:///{database_path.as_posix()}")
        self.database.create_schema()
        with self.database.session() as session:
            seed_demo_data(session)
        self.session_context = self.database.session()
        self.session = self.session_context.__enter__()

    def tearDown(self) -> None:
        self.session_context.__exit__(None, None, None)
        self.database.dispose()
        self.temp_dir.cleanup()

    def toolbox(self, customer_id: str, *, verified: bool) -> SupportToolbox:
        return SupportToolbox(
            self.session,
            ToolContext(customer_id=customer_id, identity_verified=verified),
            build_retriever(),
        )

    def test_public_knowledge_search_returns_citable_evidence(self) -> None:
        toolbox = self.toolbox("cust-001", verified=False)

        result = toolbox.search_knowledge("退款几天到账？", top_k=1)

        self.assertTrue(result.success)
        self.assertEqual(result.evidence[0].source_type, "knowledge")
        self.assertEqual(result.data["hits"][0]["source"], "03_退换货政策.md")

    def test_private_order_requires_verified_identity(self) -> None:
        toolbox = self.toolbox("cust-001", verified=False)

        result = toolbox.get_my_order("order-001")

        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ToolErrorCode.AUTHENTICATION_REQUIRED)

    def test_order_tool_cannot_read_another_customers_order(self) -> None:
        toolbox = self.toolbox("cust-002", verified=True)

        result = toolbox.get_my_order("order-001")

        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ToolErrorCode.NOT_FOUND_OR_FORBIDDEN)

    def test_ticket_tool_cannot_reference_another_customers_order(self) -> None:
        toolbox = self.toolbox("cust-002", verified=True)

        result = toolbox.create_ticket(
            intent=Intent.TROUBLESHOOT,
            risk=RiskLevel.LOW,
            subject="设备异常",
            description="设备无法开机。",
            order_id="order-001",
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ToolErrorCode.NOT_FOUND_OR_FORBIDDEN)

    def test_forged_evidence_cannot_authorize_a_mutation(self) -> None:
        toolbox = self.toolbox("cust-001", verified=True)
        forged = EvidenceRef(
            source_type="knowledge",
            source_id="does-not-exist",
            excerpt="伪造证据",
        )

        result = toolbox.propose_action(
            action=ActionType.CANCEL_ORDER,
            evidence=(forged,),
            customer_confirmed=True,
            order_id="order-001",
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ToolErrorCode.POLICY_BLOCKED)

    def test_policy_document_alone_cannot_authorize_an_order_change(self) -> None:
        toolbox = self.toolbox("cust-001", verified=True)
        knowledge_result = toolbox.search_knowledge("怎么取消订单？", top_k=1)

        result = toolbox.propose_action(
            action=ActionType.CANCEL_ORDER,
            evidence=knowledge_result.evidence,
            customer_confirmed=True,
            order_id="order-001",
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ToolErrorCode.POLICY_BLOCKED)

    def test_refund_proposal_creates_pending_human_approval(self) -> None:
        toolbox = self.toolbox("cust-004", verified=True)
        order_result = toolbox.get_my_order("order-004")

        result = toolbox.propose_action(
            action=ActionType.REFUND,
            evidence=order_result.evidence,
            customer_confirmed=True,
            order_id="order-004",
            ticket_id="ticket-003",
            amount_fen=459_900,
            reason="运输损坏，订单证据已核对",
        )

        self.assertTrue(result.success)
        self.assertFalse(result.data["executed"])
        self.assertEqual(result.data["policy_decision"], "require_human_approval")
        approval = self.session.get(Approval, result.data["approval_id"])
        self.assertEqual(approval.status.value, "pending")

    def test_approval_ticket_must_match_the_target_order(self) -> None:
        toolbox = self.toolbox("cust-004", verified=True)
        other_order = toolbox.get_my_order("order-009")

        result = toolbox.propose_action(
            action=ActionType.REFUND,
            evidence=other_order.evidence,
            customer_confirmed=True,
            order_id="order-009",
            ticket_id="ticket-003",
            reason="不匹配的工单不应通过",
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ToolErrorCode.INVALID_INPUT)


if __name__ == "__main__":
    unittest.main()
