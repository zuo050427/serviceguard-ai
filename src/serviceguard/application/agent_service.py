"""在事务中执行任意 Agent 模式，并统一保存运行指标、轨迹和证据。"""

from __future__ import annotations

import time
from dataclasses import replace
from decimal import Decimal
from typing import Protocol

from sqlalchemy.orm import Session

from serviceguard.agents.gateway import heuristic_triage
from serviceguard.agents.schemas import (
    AgentOutcome,
    AgentRequest,
    OutcomeStatus,
    TraceEvent,
)
from serviceguard.application.tools import SupportToolbox
from serviceguard.domain.enums import AgentMode, RunStatus, ToolCallStatus
from serviceguard.infrastructure.orm import AgentRun
from serviceguard.infrastructure.repositories import AgentRunRepository


class AgentModeRunner(Protocol):
    """Agent 模式只要实现 run 方法，就能接入统一执行服务。"""

    def run(self, request: AgentRequest, toolbox: SupportToolbox) -> AgentOutcome:
        """执行一种编排模式并返回统一结果。"""
        ...


class AgentExecutionService:
    """运行一种 Agent 模式，并把可观测数据和业务结果放在同一事务。"""

    def __init__(self, session: Session) -> None:
        """让运行记录与当前业务操作共享事务。"""

        self.session = session
        self.repository = AgentRunRepository(session)

    def execute(
        self,
        *,
        request: AgentRequest,
        toolbox: SupportToolbox,
        runner: AgentModeRunner,
        mode: AgentMode,
        model: str,
        ticket_id: str | None = None,
        estimated_cost_rmb: Decimal = Decimal("0"),
    ) -> tuple[AgentRun, AgentOutcome]:
        """先创建运行记录；失败时回滚 Agent 副作用，并返回可展示的失败结果。"""

        # perf_counter 只用于计算经过时间，不受系统时间校准影响。
        run = self.repository.start(mode=mode, model=model, ticket_id=ticket_id)
        # 工具上下文中的 run_id 由应用层绑定，模型无法伪造审批来源。
        toolbox.context = replace(toolbox.context, agent_run_id=run.id)
        started = time.perf_counter()
        try:
            # SAVEPOINT 只包围 Agent 工作。失败会撤销工具产生的业务副作用，
            # 外层仍可保留用户消息和一条 FAILED 运行记录。
            with self.session.begin_nested():
                outcome = runner.run(request, toolbox)
                # 防止路由或实现错误把一种模式的结果伪装成另一种模式。
                if outcome.mode is not mode:
                    raise ValueError(
                        f"runner returned mode {outcome.mode.value}, expected {mode.value}"
                    )
                self._record_outcome(run, outcome)
                self.repository.finish(
                    run,
                    status=RunStatus.SUCCEEDED,
                    input_tokens=int(outcome.metadata.get("input_tokens", 0)),
                    output_tokens=int(outcome.metadata.get("output_tokens", 0)),
                    cost_rmb=estimated_cost_rmb,
                    latency_ms=round((time.perf_counter() - started) * 1_000),
                )
            return run, outcome
        except Exception as exc:
            # 面向顾客只返回通用提示；异常细节保存在运行记录中供后台排查。
            self.repository.finish(
                run,
                status=RunStatus.FAILED,
                input_tokens=0,
                output_tokens=0,
                cost_rmb=Decimal("0"),
                latency_ms=round((time.perf_counter() - started) * 1_000),
                errors=[{"type": type(exc).__name__, "message": str(exc)}],
            )
            triage = heuristic_triage(request)
            return run, AgentOutcome(
                mode=mode,
                status=OutcomeStatus.FAILED,
                answer="本次处理遇到内部错误，未执行任何业务变更。请稍后重试或联系人工客服。",
                intent=triage.intent,
                risk=triage.risk,
                specialist=triage.specialist,
                trace=(
                    TraceEvent(
                        "failure_guard",
                        "rollback_and_record",
                        "Agent 副作用已回滚，失败运行已保留",
                    ),
                ),
                metadata={"failure_type": type(exc).__name__},
            )

    def _record_outcome(self, run: AgentRun, outcome: AgentOutcome) -> None:
        """把内存中的观察轨迹和证据逐条转换为数据库记录。"""

        for sequence_no, observation in enumerate(outcome.observations, start=1):
            # 工具未被白名单允许属于“拒绝”，其他不成功情况属于“失败”。
            if observation.success:
                status = ToolCallStatus.SUCCEEDED
            elif observation.error_code == "tool_not_allowed":
                status = ToolCallStatus.REJECTED
            else:
                status = ToolCallStatus.FAILED
            self.repository.add_tool_call(
                run,
                sequence_no=sequence_no,
                tool_name=observation.tool_name,
                arguments=observation.arguments,
                status=status,
                result=observation.data,
                latency_ms=observation.latency_ms,
                error=observation.message or None if not observation.success else None,
            )

        for evidence in outcome.evidence:
            self.repository.add_evidence(
                run,
                source_type=evidence.source_type,
                source_id=evidence.source_id,
                excerpt=evidence.excerpt,
            )
