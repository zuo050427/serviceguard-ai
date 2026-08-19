"""工单状态机测试：证明合法跳转被允许，跨阶段或关闭后跳转会被阻止。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.domain.enums import TicketStatus
from serviceguard.domain.ticket_workflow import (
    InvalidTicketTransition,
    allowed_next_statuses,
    can_transition,
    require_transition,
)


class TicketWorkflowTests(unittest.TestCase):
    def test_new_ticket_can_be_triaged(self) -> None:
        self.assertTrue(can_transition(TicketStatus.NEW, TicketStatus.TRIAGED))

    def test_new_ticket_cannot_skip_to_resolved(self) -> None:
        self.assertFalse(can_transition(TicketStatus.NEW, TicketStatus.RESOLVED))

    def test_waiting_approval_can_return_to_work(self) -> None:
        self.assertIn(
            TicketStatus.IN_PROGRESS,
            allowed_next_statuses(TicketStatus.WAITING_APPROVAL),
        )

    def test_resolved_ticket_can_be_reopened(self) -> None:
        self.assertTrue(can_transition(TicketStatus.RESOLVED, TicketStatus.IN_PROGRESS))

    def test_closed_ticket_is_terminal(self) -> None:
        self.assertEqual(allowed_next_statuses(TicketStatus.CLOSED), frozenset())
        with self.assertRaises(InvalidTicketTransition):
            require_transition(TicketStatus.CLOSED, TicketStatus.IN_PROGRESS)


if __name__ == "__main__":
    unittest.main()
