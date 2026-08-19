"""定义工单状态机，只允许合法的生命周期流转。"""

from __future__ import annotations

from serviceguard.domain.enums import TicketStatus


class InvalidTicketTransition(ValueError):
    """代码尝试非法状态跳转时抛出。"""


# 字典的键是当前状态，值是它可以到达的下一组状态。
# 使用 frozenset 防止运行时被意外修改。
_ALLOWED_TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    TicketStatus.NEW: frozenset({TicketStatus.TRIAGED, TicketStatus.CLOSED}),
    TicketStatus.TRIAGED: frozenset(
        {
            TicketStatus.IN_PROGRESS,
            TicketStatus.WAITING_APPROVAL,
            TicketStatus.ESCALATED,
            TicketStatus.CLOSED,
        }
    ),
    TicketStatus.IN_PROGRESS: frozenset(
        {TicketStatus.WAITING_APPROVAL, TicketStatus.ESCALATED, TicketStatus.RESOLVED}
    ),
    TicketStatus.WAITING_APPROVAL: frozenset(
        {TicketStatus.IN_PROGRESS, TicketStatus.ESCALATED, TicketStatus.CLOSED}
    ),
    TicketStatus.ESCALATED: frozenset(
        {TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED, TicketStatus.CLOSED}
    ),
    TicketStatus.RESOLVED: frozenset({TicketStatus.IN_PROGRESS, TicketStatus.CLOSED}),
    TicketStatus.CLOSED: frozenset(),
}


def allowed_next_statuses(current: TicketStatus) -> frozenset[TicketStatus]:
    """查询某个状态允许到达的全部下一状态。"""
    return _ALLOWED_TRANSITIONS[current]


def can_transition(current: TicketStatus, target: TicketStatus) -> bool:
    """只判断能否跳转，不抛异常。"""
    return target in allowed_next_statuses(current)


def require_transition(current: TicketStatus, target: TicketStatus) -> None:
    """强制校验跳转；非法时立即阻止业务继续执行。"""
    if not can_transition(current, target):
        raise InvalidTicketTransition(f"cannot move ticket from {current.value} to {target.value}")
