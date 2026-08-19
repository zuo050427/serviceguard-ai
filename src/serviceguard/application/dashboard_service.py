"""内部客服仪表盘的只读用例，不在这里执行业务写操作。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from serviceguard.application.support_service import NotFoundError
from serviceguard.domain.enums import ApprovalStatus, TicketStatus
from serviceguard.infrastructure.orm import AgentRun, Approval, Customer, Ticket
from serviceguard.infrastructure.repositories import (
    AgentRunRepository,
    ApprovalRepository,
    CustomerRepository,
    TicketRepository,
)


class DashboardService:
    """通过 Repository 暴露有限的后台查询，避免路由层直接操作数据库。"""

    def __init__(self, session: Session) -> None:
        """用当前只读事务构造四类 Repository。"""

        self.customers = CustomerRepository(session)
        self.tickets = TicketRepository(session)
        self.approvals = ApprovalRepository(session)
        self.runs = AgentRunRepository(session)

    def list_customers(self) -> list[Customer]:
        """列出演示顾客，供工作台选择测试身份。"""

        return self.customers.list()

    def list_tickets(self, *, status: TicketStatus | None = None) -> list[Ticket]:
        """列出全部或指定状态的工单。"""

        return self.tickets.list(status=status)

    def list_approvals(self, *, status: ApprovalStatus | None = None) -> list[Approval]:
        """列出全部或指定状态的人工审批。"""

        return self.approvals.list(status=status)

    def list_runs(self) -> list[AgentRun]:
        """列出最近的 Agent 运行摘要。"""

        return self.runs.list()

    def get_run(self, run_id: str) -> AgentRun:
        """读取一次运行及其工具调用、证据明细。"""

        run = self.runs.get_with_details(run_id)
        if run is None:
            raise NotFoundError("Agent 运行记录不存在")
        return run
