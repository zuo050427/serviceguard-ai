"""连接“模型计划”和“受限业务工具”的参数校验桥梁。"""

from __future__ import annotations

import time

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from serviceguard.agents.schemas import (
    ActionProposal,
    AgentRequest,
    PlannedToolCall,
    ToolObservation,
)
from serviceguard.application.tools import SupportToolbox
from serviceguard.domain.enums import Intent, RiskLevel


class SearchArguments(BaseModel):
    """知识检索参数：禁止额外字段，并限制文本和返回数量。"""

    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=10)


class IdentifierArguments(BaseModel):
    """私有资源编号参数；实际值会优先绑定可信 AgentRequest。"""

    model_config = ConfigDict(extra="forbid")
    order_id: str | None = None
    ticket_id: str | None = None


class CreateTicketArguments(BaseModel):
    """创建工单参数，使用 Pydantic 限制枚举与文本长度。"""

    model_config = ConfigDict(extra="forbid")
    intent: Intent
    risk: RiskLevel
    subject: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=4_000)
    order_id: str | None = None


def _observation(
    tool_name: str,
    result,
    *,
    arguments: dict | None = None,
    latency_ms: int = 0,
) -> ToolObservation:
    """把业务 ToolResult 转为 Agent 工作流统一使用的观察对象。"""

    return ToolObservation(
        tool_name=tool_name,
        success=result.success,
        data=result.data,
        arguments=arguments or {},
        evidence=result.evidence,
        error_code=result.error_code.value if result.error_code else None,
        message=result.message,
        latency_ms=latency_ms,
    )


class ToolExecutor:
    """执行白名单内的工具，并将参数错误转换为可观测失败。"""

    def __init__(self, toolbox: SupportToolbox) -> None:
        """绑定当前请求专属的安全 Toolbox。"""

        self.toolbox = toolbox

    def execute_calls(
        self,
        calls: list[PlannedToolCall],
        *,
        allowed_tools: tuple[str, ...],
        request: AgentRequest | None = None,
    ) -> tuple[ToolObservation, ...]:
        """按计划顺序执行工具；越权工具不会被调用，只留下拒绝记录。"""

        observations: list[ToolObservation] = []
        for call in calls:
            started = time.perf_counter()
            # Pydantic 限制了全局工具名，这里再限制“当前专家角色”可以用哪些工具。
            if call.name not in allowed_tools:
                observations.append(
                    ToolObservation(
                        tool_name=call.name,
                        success=False,
                        data={},
                        arguments=dict(call.arguments),
                        error_code="tool_not_allowed",
                        message="当前 Agent 角色无权使用此工具",
                        latency_ms=round((time.perf_counter() - started) * 1_000),
                    )
                )
                continue
            try:
                if call.name == "search_knowledge":
                    # 检索问题绑定到应用层准备的请求，模型不能偷偷替换检索目标。
                    raw_query = call.arguments.get("query")
                    query = raw_query if isinstance(raw_query, str) else ""
                    if request is not None:
                        query = request.effective_retrieval_query
                    raw_top_k = call.arguments.get("top_k", 5)
                    try:
                        top_k = int(raw_top_k)
                    except (TypeError, ValueError):
                        top_k = 5
                    args = SearchArguments(query=query[:500], top_k=min(max(top_k, 1), 10))
                    result = self.toolbox.search_knowledge(args.query, top_k=args.top_k)
                elif call.name == "get_my_order":
                    # 可信请求中已有订单号时，覆盖模型参数，防止模型改查其他订单。
                    bound_order_id = request.order_id if request is not None else None
                    args = IdentifierArguments(
                        order_id=bound_order_id or call.arguments.get("order_id")
                    )
                    if not args.order_id:
                        raise ValueError("order_id 为必填参数")
                    result = self.toolbox.get_my_order(args.order_id)
                elif call.name == "get_my_ticket":
                    # 工单号同样绑定到可信请求字段。
                    bound_ticket_id = request.ticket_id if request is not None else None
                    args = IdentifierArguments(
                        ticket_id=bound_ticket_id or call.arguments.get("ticket_id")
                    )
                    if not args.ticket_id:
                        raise ValueError("ticket_id 为必填参数")
                    result = self.toolbox.get_my_ticket(args.ticket_id)
                elif call.name == "create_ticket":
                    args = CreateTicketArguments.model_validate(call.arguments)
                    result = self.toolbox.create_ticket(**args.model_dump())
                else:
                    raise ValueError("不支持的工具名称")
                observations.append(
                    _observation(
                        call.name,
                        result,
                        arguments=args.model_dump(mode="json", exclude_none=True),
                        latency_ms=round((time.perf_counter() - started) * 1_000),
                    )
                )
            except (ValidationError, ValueError) as exc:
                # 参数错误属于预期失败，记录到轨迹而不是让整个 Agent 崩溃。
                observations.append(
                    ToolObservation(
                        tool_name=call.name,
                        success=False,
                        data={},
                        arguments=dict(call.arguments),
                        error_code="invalid_tool_arguments",
                        message=str(exc),
                        latency_ms=round((time.perf_counter() - started) * 1_000),
                    )
                )
        return tuple(observations)

    def execute_proposal(
        self,
        request: AgentRequest,
        proposal: ActionProposal,
        observations: tuple[ToolObservation, ...],
    ) -> ToolObservation:
        """收集已验证证据并把动作建议交给 Toolbox 的确定性策略检查。"""

        started = time.perf_counter()
        # 只使用真实工具观察中出现过的证据，模型不能在 proposal 中自造证据。
        evidence_by_id = {
            evidence.source_id: evidence
            for observation in observations
            for evidence in observation.evidence
        }
        result = self.toolbox.propose_action(
            action=proposal.action,
            evidence=tuple(evidence_by_id.values()),
            customer_confirmed=request.customer_confirmed,
            order_id=proposal.order_id,
            ticket_id=proposal.ticket_id,
            amount_fen=proposal.amount_fen,
            reason=proposal.reason,
        )
        return _observation(
            "propose_action",
            result,
            arguments=proposal.model_dump(mode="json"),
            latency_ms=round((time.perf_counter() - started) * 1_000),
        )
