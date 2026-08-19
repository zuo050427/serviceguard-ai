"""安全策略测试：覆盖身份、证据、用户确认和高风险人工审批四道防线。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.domain.enums import ActionType, PolicyDecision
from serviceguard.domain.models import ActionRequest
from serviceguard.domain.policy import evaluate_action


def make_request(action: ActionType, **overrides) -> ActionRequest:
    """先创建一份默认合法请求，每个测试只覆盖自己关心的字段。"""

    values = {
        "action": action,
        "customer_id": "customer-001",
        "identity_verified": True,
        "has_evidence": True,
        "customer_confirmed": True,
    }
    values.update(overrides)
    return ActionRequest(**values)


class PolicyTests(unittest.TestCase):
    def test_public_answer_is_allowed_without_identity(self) -> None:
        result = evaluate_action(
            make_request(
                ActionType.ANSWER,
                identity_verified=False,
                has_evidence=False,
                customer_confirmed=False,
            )
        )

        self.assertEqual(result.decision, PolicyDecision.ALLOW)

    def test_private_order_query_requires_identity(self) -> None:
        result = evaluate_action(make_request(ActionType.QUERY_ORDER, identity_verified=False))

        self.assertEqual(result.decision, PolicyDecision.BLOCK)

    def test_mutation_without_evidence_is_blocked(self) -> None:
        result = evaluate_action(make_request(ActionType.CANCEL_ORDER, has_evidence=False))

        self.assertEqual(result.decision, PolicyDecision.BLOCK)

    def test_mutation_requires_explicit_confirmation(self) -> None:
        result = evaluate_action(make_request(ActionType.CANCEL_ORDER, customer_confirmed=False))

        self.assertEqual(result.decision, PolicyDecision.REQUIRE_CONFIRMATION)

    def test_cancel_can_proceed_after_checks(self) -> None:
        result = evaluate_action(make_request(ActionType.CANCEL_ORDER))

        self.assertEqual(result.decision, PolicyDecision.ALLOW)

    def test_refund_requires_human_approval(self) -> None:
        result = evaluate_action(make_request(ActionType.REFUND, amount_fen=9_900))

        self.assertEqual(result.decision, PolicyDecision.REQUIRE_HUMAN_APPROVAL)

    def test_replacement_requires_human_approval(self) -> None:
        result = evaluate_action(make_request(ActionType.REPLACEMENT))

        self.assertEqual(result.decision, PolicyDecision.REQUIRE_HUMAN_APPROVAL)


if __name__ == "__main__":
    unittest.main()
