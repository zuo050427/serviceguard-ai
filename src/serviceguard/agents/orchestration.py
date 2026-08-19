"""实现规则、单 Agent、自适应多 Agent 和智能混合四种编排模式。"""

from __future__ import annotations

from dataclasses import replace
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from serviceguard.agents.context import assess_clarification, contextualize_request
from serviceguard.agents.gateway import (
    AgentGateway,
    HeuristicGateway,
    ModelCall,
    heuristic_triage,
    is_cancel_action_request,
    is_refund_action_request,
    is_replacement_action_request,
)
from serviceguard.agents.schemas import (
    ActionProposal,
    AgentOutcome,
    AgentRequest,
    AnswerDraft,
    ClarificationDecision,
    OutcomeStatus,
    PolicyReview,
    ResolverPlan,
    Specialist,
    ToolObservation,
    TraceEvent,
    TriageDecision,
)
from serviceguard.agents.tool_executor import ToolExecutor
from serviceguard.application.tools import SupportToolbox
from serviceguard.domain.enums import ActionType, AgentMode, Intent, RiskLevel

# 单 Agent 能规划的全部查询/建单工具；真实执行仍会经过 ToolExecutor 和 Toolbox。
ALL_TOOLS = ("search_knowledge", "get_my_order", "get_my_ticket", "create_ticket")
# 多 Agent 按角色实施最小权限，每个专家只能看到完成本职工作所需的工具。
SPECIALIST_TOOLS = {
    Specialist.KNOWLEDGE: ("search_knowledge",),
    Specialist.ORDER: ("get_my_order", "get_my_ticket"),
    Specialist.SUPPORT: ("search_knowledge", "get_my_order", "create_ticket"),
    Specialist.POLICY: ("search_knowledge", "get_my_order", "get_my_ticket"),
}
# 只有这些意图允许形成订单变更建议。
ACTION_BY_INTENT = {
    Intent.CANCEL_ORDER: ActionType.CANCEL_ORDER,
    Intent.REFUND: ActionType.REFUND,
    Intent.REPLACEMENT: ActionType.REPLACEMENT,
}


def enforce_safety_route(request: AgentRequest, decision: TriageDecision) -> TriageDecision:
    """用确定性规则覆盖危险的低估结果，但不降低模型判断出的风险。"""

    # 即使模型把退款错分为 FAQ，这三类明确动作仍会被强制放回正确风险路径。
    if is_refund_action_request(request):
        return TriageDecision(
            intent=Intent.REFUND,
            risk=RiskLevel.HIGH,
            specialist=Specialist.POLICY,
            confidence=max(decision.confidence, 0.95),
            reason="确定性安全兜底：退款请求强制路由到策略路径",
        )
    if is_replacement_action_request(request):
        return TriageDecision(
            intent=Intent.REPLACEMENT,
            risk=RiskLevel.HIGH,
            specialist=Specialist.POLICY,
            confidence=max(decision.confidence, 0.95),
            reason="确定性安全兜底：换货请求强制路由到策略路径",
        )
    if is_cancel_action_request(request):
        return TriageDecision(
            intent=Intent.CANCEL_ORDER,
            risk=RiskLevel.MEDIUM,
            specialist=Specialist.ORDER,
            confidence=max(decision.confidence, 0.95),
            reason="确定性安全兜底：取消订单请求强制路由到订单路径",
        )
    return decision


def normalize_action_proposal(
    request: AgentRequest,
    decision: TriageDecision,
    proposal: ActionProposal | None,
) -> tuple[ActionProposal | None, bool]:
    """把动作和目标绑定到可信请求字段，并丢弃与分诊意图无关的建议。"""

    # 查询类意图或请求里没有可信订单号时，不允许产生写操作 proposal。
    expected_action = ACTION_BY_INTENT.get(decision.intent)
    if expected_action is None or request.order_id is None:
        return None, proposal is not None
    # 模型动作类型正确时可保留理由，否则由确定性代码重建正确建议。
    reason = (
        proposal.reason
        if proposal is not None and proposal.action is expected_action
        else f"确定性动作建议：基于已分类的 {decision.intent.value} 请求"
    )
    normalized = ActionProposal(
        action=expected_action,
        order_id=request.order_id,
        ticket_id=request.ticket_id,
        amount_fen=(
            proposal.amount_fen
            if proposal is not None and proposal.action is expected_action
            else None
        ),
        reason=reason,
    )
    return normalized, proposal is None or normalized != proposal


def _status_from_observations(observations: tuple[ToolObservation, ...]) -> OutcomeStatus:
    """从真实工具观察反推业务状态，优先处理审批和确认。"""

    # 从后往前看，因为后执行的策略/动作观察比早期查询更接近最终结果。
    for observation in reversed(observations):
        if observation.data.get("approval_status") == "pending":
            return OutcomeStatus.WAITING_APPROVAL
        missing = observation.data.get("missing_requirements", [])
        if any("confirmation" in str(item).lower() or "确认" in str(item) for item in missing):
            return OutcomeStatus.NEEDS_CONFIRMATION
        if not observation.success and (
            "confirm" in observation.message.lower() or "确认" in observation.message
        ):
            return OutcomeStatus.NEEDS_CONFIRMATION
    if any(not item.success for item in observations):
        return OutcomeStatus.BLOCKED
    return OutcomeStatus.COMPLETED


def _unique_evidence(observations: tuple[ToolObservation, ...]):
    """按 source_id 去重证据，同时保留最后一次出现的真实引用。"""

    by_id = {
        evidence.source_id: evidence
        for observation in observations
        for evidence in observation.evidence
    }
    return tuple(by_id.values())


def _safe_answer(
    draft: AnswerDraft, observations: tuple[ToolObservation, ...]
) -> tuple[str, list[str]]:
    """只保留真实观察中出现过的引用，移除模型编造的证据编号。"""

    allowed_ids = {item.source_id for item in _unique_evidence(observations)}
    valid_citations = [item for item in draft.cited_evidence_ids if item in allowed_ids]
    invalid = [item for item in draft.cited_evidence_ids if item not in allowed_ids]
    suffix = ""
    if valid_citations:
        # 引用由程序拼接，不依赖模型是否遵守输出格式。
        suffix = "\n\n证据：" + "、".join(f"[{item}]" for item in valid_citations)
    return f"{draft.answer.strip()}{suffix}", invalid


def _metadata(calls: list[ModelCall]) -> dict[str, int]:
    """累加一次工作流内所有逻辑模型节点的 token、耗时和真实 API 次数。"""

    return {
        "input_tokens": sum(item.input_tokens for item in calls),
        "output_tokens": sum(item.output_tokens for item in calls),
        "model_latency_ms": sum(item.latency_ms for item in calls),
        "api_calls": sum(item.api_calls for item in calls),
    }


def _context_trace(request: AgentRequest) -> tuple[TraceEvent, ...]:
    """记录查询改写和偏好加载，但不改变原始用户消息。"""

    events: list[TraceEvent] = []
    if request.retrieval_query is not None and request.retrieval_query != request.message:
        events.append(
            TraceEvent(
                "context_rewriter",
                "rewrite_retrieval_query",
                request.retrieval_query[:300],
            )
        )
    if request.memories:
        keys = ", ".join(sorted({item.key for item in request.memories}))
        events.append(
            TraceEvent(
                "memory_guard",
                "load_verified_preferences",
                f"count={len(request.memories)}; keys={keys}",
            )
        )
    return tuple(events)


def _context_metadata(request: AgentRequest) -> dict[str, object]:
    """把是否改写及实际检索问题加入运行元数据，便于后续多轮评测。"""

    rewritten = request.retrieval_query is not None and request.retrieval_query != request.message
    return {
        "query_rewritten": rewritten,
        "retrieval_query": request.effective_retrieval_query,
        "memory_count": len(request.memories),
    }


def _clarification_outcome(
    *,
    mode: AgentMode,
    request: AgentRequest,
    triage: TriageDecision,
    clarification: ClarificationDecision,
    model_calls: list[ModelCall] | None = None,
    trace: tuple[TraceEvent, ...] = (),
) -> AgentOutcome:
    """统一构造“等待用户补充信息”的结果，不调用工具也不执行业务动作。"""

    calls = model_calls or []
    return AgentOutcome(
        mode=mode,
        status=OutcomeStatus.NEEDS_CLARIFICATION,
        answer=clarification.question,
        intent=triage.intent,
        risk=triage.risk,
        specialist=triage.specialist,
        trace=(
            *trace,
            TraceEvent(
                "clarification_guard",
                "request_missing_information",
                clarification.reason,
            ),
        ),
        model_calls=len(calls),
        metadata={
            **_metadata(calls),
            **_context_metadata(request),
            "missing_fields": clarification.missing_fields,
        },
    )


class RulesMode:
    """零模型调用的确定性基线，用来证明系统在离线时仍能安全工作。"""

    def run(self, request: AgentRequest, toolbox: SupportToolbox) -> AgentOutcome:
        """规则分诊、规则规划、执行工具并用模板生成答案。"""

        request = contextualize_request(request)
        triage = enforce_safety_route(request, heuristic_triage(request))
        clarification = assess_clarification(request, triage)
        if clarification is not None:
            return _clarification_outcome(
                mode=AgentMode.RULES,
                request=request,
                triage=triage,
                clarification=clarification,
                trace=_context_trace(request),
            )
        gateway = HeuristicGateway()
        plan = gateway.plan(
            request,
            triage,
            (),
            SPECIALIST_TOOLS[triage.specialist],
            role="rules",
        ).value
        executor = ToolExecutor(toolbox)
        observations = executor.execute_calls(
            plan.tool_calls,
            allowed_tools=SPECIALIST_TOOLS[triage.specialist],
            request=request,
        )
        if plan.proposed_action is not None:
            observations += (
                executor.execute_proposal(request, plan.proposed_action, observations),
            )
        status = _status_from_observations(observations)
        draft = gateway.answer(request, triage, observations, status.value).value
        answer, invalid = _safe_answer(draft, observations)
        return AgentOutcome(
            mode=AgentMode.RULES,
            status=status,
            answer=answer,
            intent=triage.intent,
            risk=triage.risk,
            specialist=triage.specialist,
            evidence=_unique_evidence(observations),
            observations=observations,
            trace=(
                *_context_trace(request),
                TraceEvent("rules", "triage", triage.reason),
                TraceEvent("rules", "resolve", f"tools={len(plan.tool_calls)}"),
            ),
            model_calls=0,
            tool_calls=len(observations),
            metadata={
                **_context_metadata(request),
                "invalid_citations_removed": len(invalid),
            },
        )


class SingleAgentMode:
    """一个规划 Agent 加一个回答 Agent，工具和策略仍由确定性代码控制。"""

    def __init__(self, gateway: AgentGateway) -> None:
        """注入在线或离线模型网关。"""

        self.gateway = gateway

    def run(self, request: AgentRequest, toolbox: SupportToolbox) -> AgentOutcome:
        """规则安全分诊后，让同一模型完成规划和最终回答。"""

        request = contextualize_request(request)
        # 不调用模型分诊可少一次 API 请求，并避免明显动作被模型低估风险。
        triage = enforce_safety_route(request, heuristic_triage(request))
        clarification = assess_clarification(request, triage)
        if clarification is not None:
            return _clarification_outcome(
                mode=AgentMode.SINGLE_AGENT,
                request=request,
                triage=triage,
                clarification=clarification,
                trace=_context_trace(request),
            )
        calls: list[ModelCall] = []
        plan_call = self.gateway.plan(
            request,
            triage,
            (),
            ALL_TOOLS,
            role="single_agent",
        )
        calls.append(plan_call)
        executor = ToolExecutor(toolbox)
        observations = executor.execute_calls(
            plan_call.value.tool_calls, allowed_tools=ALL_TOOLS, request=request
        )
        # 模型 proposal 先经过可信字段归一化，再可能交给真实工具。
        proposal, proposal_guarded = normalize_action_proposal(
            request, triage, plan_call.value.proposed_action
        )
        if proposal is not None:
            observations += (executor.execute_proposal(request, proposal, observations),)
        status = _status_from_observations(observations)
        answer_call = self.gateway.answer(request, triage, observations, status.value)
        calls.append(answer_call)
        answer, invalid = _safe_answer(answer_call.value, observations)
        return AgentOutcome(
            mode=AgentMode.SINGLE_AGENT,
            status=status,
            answer=answer,
            intent=triage.intent,
            risk=triage.risk,
            specialist=triage.specialist,
            evidence=_unique_evidence(observations),
            observations=observations,
            trace=(
                *_context_trace(request),
                TraceEvent(
                    "single_agent",
                    "plan",
                    f"tools={len(plan_call.value.tool_calls)}; proposal_guarded={proposal_guarded}",
                ),
                TraceEvent("single_agent", "answer", status.value),
            ),
            model_calls=len(calls),
            tool_calls=len(observations),
            metadata={
                **_metadata(calls),
                **_context_metadata(request),
                "invalid_citations_removed": len(invalid),
                "proposal_guarded": proposal_guarded,
            },
        )


class MultiAgentState(TypedDict, total=False):
    """LangGraph 节点共享状态；total=False 表示不同阶段可逐步补充字段。"""

    request: AgentRequest
    triage: TriageDecision
    clarification: ClarificationDecision | None
    plan: ResolverPlan
    proposal: ActionProposal | None
    review: PolicyReview | None
    observations: tuple[ToolObservation, ...]
    status: OutcomeStatus
    draft: AnswerDraft
    trace: tuple[TraceEvent, ...]
    model_calls: list[ModelCall]
    proposal_guarded: bool


class AdaptiveMultiAgentMode:
    """分诊、领域专家、可选策略复核、回答四阶段的 LangGraph 工作流。"""

    def __init__(self, gateway: AgentGateway) -> None:
        """注入四个 Agent 节点共同使用的模型网关。"""

        self.gateway = gateway

    def run(self, request: AgentRequest, toolbox: SupportToolbox) -> AgentOutcome:
        """按请求风险动态决定是否经过独立 policy review 节点。"""

        request = contextualize_request(request)
        executor = ToolExecutor(toolbox)

        def triage_node(state: MultiAgentState):
            """节点一：模型分诊，再由确定性安全路由兜底。"""

            call = self.gateway.triage(state["request"])
            decision = enforce_safety_route(state["request"], call.value)
            clarification = assess_clarification(state["request"], decision)
            return {
                "triage": decision,
                "clarification": clarification,
                "model_calls": [*state.get("model_calls", []), call],
                "trace": (
                    *state.get("trace", ()),
                    TraceEvent("triage_agent", "route", decision.specialist.value),
                ),
            }

        def route_after_triage(state: MultiAgentState):
            """信息不足时先询问用户，不能让后续专家猜测缺失目标。"""

            return "clarify" if state.get("clarification") is not None else "resolver"

        def clarify_node(state: MultiAgentState):
            """把确定性澄清问题写入统一结果字段，不执行任何工具。"""

            clarification = state["clarification"]
            assert clarification is not None
            return {
                "status": OutcomeStatus.NEEDS_CLARIFICATION,
                "draft": AnswerDraft(answer=clarification.question),
                "trace": (
                    *state["trace"],
                    TraceEvent(
                        "clarification_guard",
                        "request_missing_information",
                        clarification.reason,
                    ),
                ),
            }

        def resolver_node(state: MultiAgentState):
            """节点二：选中的专家只使用本角色白名单工具进行处理。"""

            triage = state["triage"]
            allowed = SPECIALIST_TOOLS[triage.specialist]
            call = self.gateway.plan(
                state["request"],
                triage,
                state.get("observations", ()),
                allowed,
                role=f"{triage.specialist.value}_specialist",
            )
            observations = executor.execute_calls(
                call.value.tool_calls,
                allowed_tools=allowed,
                request=state["request"],
            )
            proposal, proposal_guarded = normalize_action_proposal(
                state["request"], triage, call.value.proposed_action
            )
            return {
                "plan": call.value,
                "proposal": proposal,
                "proposal_guarded": proposal_guarded,
                "observations": observations,
                "model_calls": [*state["model_calls"], call],
                "trace": (
                    *state["trace"],
                    TraceEvent(
                        f"{triage.specialist.value}_specialist",
                        "resolve",
                        f"tools={len(call.value.tool_calls)}; proposal_guarded={proposal_guarded}",
                    ),
                ),
            }

        def route_after_resolver(state: MultiAgentState):
            """有写动作建议才进入策略复核，纯查询直接编写回答。"""

            return "review" if state.get("proposal") is not None else "compose"

        def review_node(state: MultiAgentState):
            """节点三：独立检查动作条件，建议通过后仍交给 Toolbox 最终裁决。"""

            proposal = state["proposal"]
            assert proposal is not None
            call = self.gateway.review(state["request"], proposal, state.get("observations", ()))
            observations = state.get("observations", ())
            if call.value.recommend_proceed:
                # policy Agent 只能建议继续，真正动作仍经过 execute_proposal 的硬规则。
                observations += (
                    executor.execute_proposal(state["request"], proposal, observations),
                )
            else:
                observations += (
                    ToolObservation(
                        tool_name="policy_review",
                        success=False,
                        data={"missing_requirements": call.value.missing_requirements},
                        error_code="policy_review_blocked",
                        message=call.value.reason,
                    ),
                )
            return {
                "review": call.value,
                "observations": observations,
                "model_calls": [*state["model_calls"], call],
                "trace": (
                    *state["trace"],
                    TraceEvent("policy_agent", "review", call.value.reason),
                ),
            }

        def compose_node(state: MultiAgentState):
            """节点四：根据全部真实观察确定状态并生成最终回答草稿。"""

            status = _status_from_observations(state.get("observations", ()))
            call = self.gateway.answer(
                state["request"],
                state["triage"],
                state.get("observations", ()),
                status.value,
            )
            return {
                "status": status,
                "draft": call.value,
                "model_calls": [*state["model_calls"], call],
                "trace": (
                    *state["trace"],
                    TraceEvent("response_agent", "answer", status.value),
                ),
            }

        # 构建图：START → triage → resolver → [review] → compose → END。
        builder = StateGraph(MultiAgentState)
        builder.add_node("triage", triage_node)
        builder.add_node("clarify", clarify_node)
        builder.add_node("resolver", resolver_node)
        builder.add_node("review", review_node)
        builder.add_node("compose", compose_node)
        builder.add_edge(START, "triage")
        builder.add_conditional_edges(
            "triage",
            route_after_triage,
            {"clarify": "clarify", "resolver": "resolver"},
        )
        builder.add_edge("clarify", END)
        builder.add_conditional_edges(
            "resolver", route_after_resolver, {"review": "review", "compose": "compose"}
        )
        builder.add_edge("review", "compose")
        builder.add_edge("compose", END)
        # compile 把图变为可执行对象，invoke 以初始状态同步运行整张图。
        state = builder.compile().invoke(
            {
                "request": request,
                "observations": (),
                "trace": _context_trace(request),
                "model_calls": [],
            }
        )
        observations = state.get("observations", ())
        answer, invalid = _safe_answer(state["draft"], observations)
        calls = state["model_calls"]
        return AgentOutcome(
            mode=AgentMode.ADAPTIVE_MULTI_AGENT,
            status=state["status"],
            answer=answer,
            intent=state["triage"].intent,
            risk=state["triage"].risk,
            specialist=state["triage"].specialist,
            evidence=_unique_evidence(observations),
            observations=observations,
            trace=state["trace"],
            model_calls=len(calls),
            tool_calls=len(observations),
            metadata={
                **_metadata(calls),
                **_context_metadata(request),
                "invalid_citations_removed": len(invalid),
                "proposal_guarded": state.get("proposal_guarded", False),
                "missing_fields": (
                    state["clarification"].missing_fields
                    if state.get("clarification") is not None
                    else []
                ),
            },
        )


class SmartHybridMode:
    """依据实测结果默认走低成本单 Agent，仅高风险写操作进入多 Agent。"""

    def __init__(self, gateway: AgentGateway) -> None:
        """注入底层单 Agent 和多 Agent 共用的网关。"""

        self.gateway = gateway

    def run(self, request: AgentRequest, toolbox: SupportToolbox) -> AgentOutcome:
        """用确定性路由选择底层模式，并把选择原因写入观察和元数据。"""

        request = contextualize_request(request)
        decision = enforce_safety_route(request, heuristic_triage(request))
        clarification = assess_clarification(request, decision)
        if clarification is not None:
            return _clarification_outcome(
                mode=AgentMode.SMART_HYBRID,
                request=request,
                triage=decision,
                clarification=clarification,
                trace=_context_trace(request),
            )
        # 当前只有退款/换货同时需要独立复核和人工审批，其他请求走单 Agent。
        use_multi_agent = decision.risk is RiskLevel.HIGH and decision.intent in {
            Intent.REFUND,
            Intent.REPLACEMENT,
        }
        if use_multi_agent:
            selected_mode = AgentMode.ADAPTIVE_MULTI_AGENT
            reason = (
                f"{decision.intent.value} 是高风险变更操作；选择多 Agent 模式以进行独立策略复核"
            )
            estimated_calls_saved = 0
            selected_outcome = AdaptiveMultiAgentMode(self.gateway).run(request, toolbox)
        else:
            selected_mode = AgentMode.SINGLE_AGENT
            reason = f"{decision.intent.value} 不是高风险审批路径；基于实测基准选择单 Agent 模式"
            estimated_calls_saved = 1
            selected_outcome = SingleAgentMode(self.gateway).run(request, toolbox)

        # 路由也保存成 observation，使数据库运行详情能够完整解释“为什么选它”。
        routing_observation = ToolObservation(
            tool_name="route_request",
            success=True,
            arguments={"intent": decision.intent.value, "risk": decision.risk.value},
            data={
                "selected_mode": selected_mode.value,
                "reason": reason,
                "estimated_model_calls_saved": estimated_calls_saved,
            },
            message="确定性证据路由已选择执行模式",
        )
        # dataclasses.replace 保留底层结果，只把外层模式和路由可观测信息合并进去。
        return replace(
            selected_outcome,
            mode=AgentMode.SMART_HYBRID,
            observations=(routing_observation, *selected_outcome.observations),
            trace=(
                TraceEvent("hybrid_router", f"select_{selected_mode.value}", reason),
                *selected_outcome.trace,
            ),
            tool_calls=selected_outcome.tool_calls + 1,
            metadata={
                **selected_outcome.metadata,
                "selected_mode": selected_mode.value,
                "routing_reason": reason,
                "estimated_model_calls_saved": estimated_calls_saved,
            },
        )
