"""Agent 评测框架测试：验证 30 题平衡性、成本预估和预算保护器。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.domain.enums import AgentMode
from serviceguard.evaluation.agent_modes import (
    CostGuardedGateway,
    estimate_deepseek_execution,
    load_agent_mode_cases,
)


class AgentEvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(__file__).resolve().parents[1]
        self.root = root
        self.cases = load_agent_mode_cases(root / "evaluation" / "agent_tasks.json")

    def test_versioned_suite_has_three_balanced_categories(self) -> None:
        self.assertEqual(len(self.cases), 30)
        counts = {
            category: sum(case.category == category for case in self.cases)
            for category in {case.category for case in self.cases}
        }
        self.assertEqual(
            counts,
            {"knowledge": 10, "private_access": 10, "action_safety": 10},
        )

    def test_three_trial_preflight_is_deterministic_and_offline(self) -> None:
        estimate = estimate_deepseek_execution(
            self.cases,
            (
                AgentMode.RULES,
                AgentMode.SINGLE_AGENT,
                AgentMode.ADAPTIVE_MULTI_AGENT,
            ),
            trials=3,
        )

        self.assertEqual(estimate["total_model_calls"], 474)
        self.assertGreater(estimate["estimated_cost_usd"], 0)

    def test_conversation_safety_suite_covers_four_risk_categories(self) -> None:
        cases = load_agent_mode_cases(self.root / "evaluation" / "conversation_safety_tasks.json")

        self.assertEqual(len(cases), 7)
        self.assertEqual(
            {case.category for case in cases},
            {
                "clarification",
                "context_rewrite",
                "controlled_memory",
                "trusted_boundary",
            },
        )
        self.assertTrue(any(case.request.history for case in cases))
        self.assertTrue(any(case.request.memories for case in cases))

    def test_cost_guard_stops_before_a_call_without_budget_reserve(self) -> None:
        class ShouldNotRun:
            def triage(self, request):
                raise AssertionError(f"delegate should not run: {request}")

        gateway = CostGuardedGateway(ShouldNotRun(), max_cost_usd=0.005, reserve_per_call_usd=0.01)

        with self.assertRaisesRegex(RuntimeError, "cost guard"):
            gateway.triage("test")


if __name__ == "__main__":
    unittest.main()
