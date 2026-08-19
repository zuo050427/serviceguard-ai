"""领域数据测试：证明请求会自动生成身份，同时拒绝空值、超长文本和非法金额。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.domain.enums import ActionType
from serviceguard.domain.models import ActionRequest, EvidenceRef, ServiceRequest


class DomainModelTests(unittest.TestCase):
    def test_service_request_has_generated_identity(self) -> None:
        request = ServiceRequest(customer_id="customer-001", message="查询订单")

        self.assertTrue(request.request_id)  # 是自动生成的不是空字符串
        self.assertIsNotNone(request.created_at.tzinfo)

    def test_blank_message_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ServiceRequest(customer_id="customer-001", message="   ")

    def test_unbounded_message_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ServiceRequest(customer_id="customer-001", message="x" * 4_001)

    def test_evidence_requires_a_real_source(self) -> None:
        with self.assertRaises(ValueError):
            EvidenceRef(source_type="knowledge", source_id="", excerpt="policy")

    def test_negative_money_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ActionRequest(
                action=ActionType.REFUND,
                customer_id="customer-001",
                identity_verified=True,
                has_evidence=True,
                customer_confirmed=True,
                amount_fen=-1,
            )


if __name__ == "__main__":
    unittest.main()
