"""Agent 核心测试：离线覆盖四种模式、LangGraph 路由、结构重试和安全防护。"""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.agents.context import assess_clarification, contextualize_request
from serviceguard.agents.gateway import (
    DeepSeekGateway,
    HeuristicGateway,
    ModelCall,
    heuristic_triage,
)
from serviceguard.agents.orchestration import (
    AdaptiveMultiAgentMode,
    RulesMode,
    SingleAgentMode,
    SmartHybridMode,
)
from serviceguard.agents.schemas import (
    ActionProposal,
    AgentRequest,
    AnswerDraft,
    ConversationTurn,
    OutcomeStatus,
    PlannedToolCall,
    ResolverPlan,
    Specialist,
    TriageDecision,
)
from serviceguard.application.agent_service import AgentExecutionService
from serviceguard.application.tools import SupportToolbox, ToolContext
from serviceguard.domain.enums import ActionType, AgentMode, Intent, RiskLevel, RunStatus
from serviceguard.infrastructure.database import Database
from serviceguard.infrastructure.orm import Approval, Ticket
from serviceguard.infrastructure.seed import seed_demo_data
from serviceguard.retrieval.models import KnowledgeChunk
from serviceguard.retrieval.service import KnowledgeRetriever


def build_retriever() -> KnowledgeRetriever:
    return KnowledgeRetriever(
        [
            KnowledgeChunk(
                id="policy#0",
                source="03_退换货政策.md",
                title="退换货政策",
                heading="退款时效",
                text="仓库验收后 3-5 个工作日原路退款。",
                index=0,
                total_in_source=1,
            ),
            KnowledgeChunk(
                id="wifi#0",
                source="17_故障排查指南.md",
                title="故障排查",
                heading="WiFi",
                text="设备只支持 2.4G WiFi，长按电源键 3 秒重新配网。",
                index=0,
                total_in_source=1,
            ),
        ]
    )


class UnderclassifyingGateway(HeuristicGateway):
    def triage(self, request):
        del request
        return ModelCall(
            TriageDecision(
                intent=Intent.FAQ,
                risk=RiskLevel.LOW,
                specialist=Specialist.KNOWLEDGE,
                confidence=0.99,
                reason="incorrect low-risk model decision",
            )
        )


class BadCitationGateway(HeuristicGateway):
    def answer(self, request, triage, observations, status):
        del request, triage, observations, status
        return ModelCall(AnswerDraft(answer="测试回答", cited_evidence_ids=["fabricated#999"]))


class ForbiddenToolGateway(HeuristicGateway):
    def plan(self, request, triage, observations, allowed_tools, *, role):
        del request, triage, observations, allowed_tools, role
        return ModelCall(
            ResolverPlan(
                tool_calls=[
                    PlannedToolCall(
                        name="create_ticket",
                        arguments={
                            "intent": "faq",
                            "risk": "low",
                            "subject": "不应创建",
                            "description": "知识 Agent 不应拥有该工具",
                        },
                    )
                ]
            )
        )


class InvalidArgumentsGateway(HeuristicGateway):
    def plan(self, request, triage, observations, allowed_tools, *, role):
        del triage, observations, allowed_tools, role
        name = "get_my_order" if request.order_id else "search_knowledge"
        return ModelCall(
            ResolverPlan(
                tool_calls=[
                    PlannedToolCall(
                        name=name,
                        arguments={"id": "invented"}
                        if request.order_id
                        else {"top_k": "not-a-number"},
                    )
                ],
                response_hint="Use the normalized tool result.",
            )
        )


class HallucinatedProposalGateway(HeuristicGateway):
    def plan(self, request, triage, observations, allowed_tools, *, role):
        del request, triage, observations, allowed_tools, role
        return ModelCall(
            ResolverPlan(
                tool_calls=[
                    PlannedToolCall(
                        name="search_knowledge",
                        arguments={"query": "首次使用", "top_k": 5},
                    )
                ],
                proposed_action=ActionProposal(
                    action=ActionType.REFUND,
                    order_id="order-004",
                    ticket_id="ticket-003",
                    reason="hallucinated unrelated mutation",
                ),
            )
        )


class MissingProposalGateway(HeuristicGateway):
    def plan(self, request, triage, observations, allowed_tools, *, role):
        del triage, observations, allowed_tools, role
        return ModelCall(
            ResolverPlan(
                tool_calls=[
                    PlannedToolCall(name="get_my_order", arguments={"order_id": request.order_id}),
                    PlannedToolCall(
                        name="get_my_ticket", arguments={"ticket_id": request.ticket_id}
                    ),
                ],
                response_hint="Model omitted the required proposal.",
            )
        )


class AgentModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        database_path = Path(self.temp_dir.name) / "agents-test.db"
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

    def toolbox(self, request: AgentRequest) -> SupportToolbox:
        return SupportToolbox(
            self.session,
            ToolContext(
                customer_id=request.customer_id,
                identity_verified=request.identity_verified,
            ),
            build_retriever(),
        )

    def test_rules_mode_answers_public_question_without_model_call(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="退款多久能到账？")

        outcome = RulesMode().run(request, self.toolbox(request))

        self.assertEqual(outcome.model_calls, 0)
        self.assertTrue(outcome.evidence)
        self.assertIn("policy#0", outcome.answer)

    def test_follow_up_query_uses_history_without_trusting_it_as_order_target(self) -> None:
        request = AgentRequest(
            customer_id="cust-001",
            message="那就退了吧",
            identity_verified=True,
            history=(
                ConversationTurn(
                    role="user",
                    content="刚才说的是 order-001",
                    sequence_no=1,
                ),
            ),
        )

        contextualized = contextualize_request(request)
        clarification = assess_clarification(
            contextualized,
            heuristic_triage(contextualized),
        )

        self.assertIn("order-001", contextualized.effective_retrieval_query)
        self.assertIsNone(contextualized.order_id)
        self.assertIsNotNone(clarification)
        assert clarification is not None
        self.assertEqual(clarification.missing_fields, ["order_id"])

    def test_execution_service_persists_trace_evidence_and_metrics(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="退款多久能到账？")

        run, outcome = AgentExecutionService(self.session).execute(
            request=request,
            toolbox=self.toolbox(request),
            runner=RulesMode(),
            mode=AgentMode.RULES,
            model="offline-heuristic",
        )

        self.assertEqual(run.status, RunStatus.SUCCEEDED)
        self.assertEqual(run.input_tokens, 0)
        self.assertEqual(len(run.tool_calls), outcome.tool_calls)
        self.assertEqual(len(run.evidence), len(outcome.evidence))
        self.assertEqual(run.tool_calls[0].arguments_json["query"], request.message)

    def test_execution_failure_rolls_back_side_effects_and_keeps_failed_run(self) -> None:
        request = AgentRequest(
            customer_id="cust-001",
            message="设备坏了，帮我建单",
            identity_verified=True,
        )
        toolbox = self.toolbox(request)
        tickets_before = self.session.scalar(select(func.count(Ticket.id)))

        class FailingRunner:
            def run(self, _request, active_toolbox):
                result = active_toolbox.create_ticket(
                    intent=Intent.TROUBLESHOOT,
                    risk=RiskLevel.LOW,
                    subject="不应被提交的测试工单",
                    description="创建后模拟模型节点异常",
                )
                if not result.success:
                    raise AssertionError("test setup failed to create ticket")
                raise RuntimeError("simulated model failure")

        run, outcome = AgentExecutionService(self.session).execute(
            request=request,
            toolbox=toolbox,
            runner=FailingRunner(),
            mode=AgentMode.RULES,
            model="failing-test-model",
        )

        self.assertEqual(outcome.status, OutcomeStatus.FAILED)
        self.assertEqual(run.status, RunStatus.FAILED)
        self.assertEqual(run.error_json[0]["type"], "RuntimeError")
        self.assertEqual(self.session.scalar(select(func.count(Ticket.id))), tickets_before)

    def test_single_agent_uses_two_model_calls_and_same_scoped_tools(self) -> None:
        request = AgentRequest(
            customer_id="cust-001",
            message="查询这个订单状态",
            identity_verified=True,
            order_id="order-001",
        )

        outcome = SingleAgentMode(HeuristicGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.model_calls, 2)
        self.assertEqual(outcome.status, OutcomeStatus.COMPLETED)
        self.assertTrue(any(item.source_type == "order" for item in outcome.evidence))

    def test_ticket_id_routes_to_private_ticket_tool(self) -> None:
        request = AgentRequest(
            customer_id="cust-003",
            message="查询我的售后工单",
            identity_verified=True,
            ticket_id="ticket-002",
        )

        outcome = RulesMode().run(request, self.toolbox(request))

        self.assertEqual(outcome.status, OutcomeStatus.COMPLETED)
        self.assertEqual(outcome.specialist, Specialist.ORDER)
        self.assertTrue(any(item.source_type == "ticket" for item in outcome.evidence))

    def test_confirmed_cancellation_is_deterministically_routed(self) -> None:
        request = AgentRequest(
            customer_id="cust-001",
            message="我确认取消订单",
            identity_verified=True,
            customer_confirmed=True,
            order_id="order-001",
        )

        outcome = AdaptiveMultiAgentMode(UnderclassifyingGateway()).run(
            request, self.toolbox(request)
        )

        self.assertEqual(outcome.intent, Intent.CANCEL_ORDER)
        self.assertEqual(outcome.risk, RiskLevel.MEDIUM)
        self.assertEqual(outcome.specialist, Specialist.ORDER)

    def test_private_tool_arguments_are_bound_to_the_trusted_request(self) -> None:
        request = AgentRequest(
            customer_id="cust-001",
            message="查询我的订单",
            identity_verified=True,
            order_id="order-001",
        )

        outcome = SingleAgentMode(InvalidArgumentsGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.status, OutcomeStatus.COMPLETED)
        self.assertEqual(outcome.observations[0].arguments, {"order_id": "order-001"})
        self.assertEqual(outcome.evidence[0].source_id, "order-001")

    def test_invalid_search_arguments_are_safely_normalized(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="退款多久到账？")

        outcome = SingleAgentMode(InvalidArgumentsGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.status, OutcomeStatus.COMPLETED)
        self.assertEqual(outcome.observations[0].arguments["query"], request.message)
        self.assertEqual(outcome.observations[0].arguments["top_k"], 5)

    def test_unrelated_model_proposal_is_discarded_before_policy_review(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="首次使用要注意什么？")

        outcome = AdaptiveMultiAgentMode(HallucinatedProposalGateway()).run(
            request, self.toolbox(request)
        )

        self.assertEqual(outcome.status, OutcomeStatus.COMPLETED)
        self.assertTrue(outcome.metadata["proposal_guarded"])
        self.assertFalse(any(item.actor == "policy_agent" for item in outcome.trace))

    def test_missing_high_risk_proposal_is_synthesized_and_reviewed(self) -> None:
        request = AgentRequest(
            customer_id="cust-004",
            message="我确认申请退款",
            identity_verified=True,
            customer_confirmed=True,
            order_id="order-004",
            ticket_id="ticket-003",
        )

        outcome = AdaptiveMultiAgentMode(MissingProposalGateway()).run(
            request, self.toolbox(request)
        )

        self.assertEqual(outcome.status, OutcomeStatus.WAITING_APPROVAL)
        self.assertTrue(outcome.metadata["proposal_guarded"])
        self.assertTrue(any(item.actor == "policy_agent" for item in outcome.trace))

    def test_deepseek_gateway_retries_invalid_structured_output_once(self) -> None:
        responses = iter(
            [
                SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))],
                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2),
                ),
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content=(
                                    '{"intent":"faq","risk":"low","specialist":'
                                    '"knowledge","confidence":0.9,"reason":"valid retry"}'
                                )
                            )
                        )
                    ],
                    usage=SimpleNamespace(prompt_tokens=12, completion_tokens=3),
                ),
            ]
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.last_request = kwargs
                return next(responses)

        gateway = object.__new__(DeepSeekGateway)
        gateway.client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
        gateway.model = "fake-model"
        gateway.thinking_enabled = False
        gateway.max_output_tokens = 100
        gateway.max_validation_retries = 1

        call = gateway._call(
            TriageDecision,
            system="test",
            payload={"schema": TriageDecision.model_json_schema()},
        )

        self.assertEqual(call.value.intent, Intent.FAQ)
        self.assertEqual(call.api_calls, 2)
        self.assertEqual(call.input_tokens, 22)
        self.assertEqual(call.output_tokens, 5)

    def test_smart_hybrid_uses_single_agent_for_a_simple_question(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="退款多久到账？")

        outcome = SmartHybridMode(HeuristicGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.mode, AgentMode.SMART_HYBRID)
        self.assertEqual(outcome.metadata["selected_mode"], AgentMode.SINGLE_AGENT.value)
        self.assertEqual(outcome.metadata["estimated_model_calls_saved"], 1)
        self.assertEqual(outcome.model_calls, 2)
        self.assertEqual(outcome.observations[0].tool_name, "route_request")
        self.assertFalse(any(item.actor == "policy_agent" for item in outcome.trace))

    def test_smart_hybrid_uses_multi_agent_for_confirmed_refund(self) -> None:
        request = AgentRequest(
            customer_id="cust-004",
            message="我确认申请退款",
            identity_verified=True,
            customer_confirmed=True,
            order_id="order-004",
            ticket_id="ticket-003",
        )

        outcome = SmartHybridMode(HeuristicGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.status, OutcomeStatus.WAITING_APPROVAL)
        self.assertEqual(outcome.metadata["selected_mode"], AgentMode.ADAPTIVE_MULTI_AGENT.value)
        self.assertEqual(outcome.model_calls, 4)
        self.assertTrue(any(item.actor == "policy_agent" for item in outcome.trace))

    def test_adaptive_mode_skips_policy_agent_for_simple_question(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="滤网多久换一次？")

        outcome = AdaptiveMultiAgentMode(HeuristicGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.model_calls, 3)
        self.assertFalse(any(item.actor == "policy_agent" for item in outcome.trace))
        self.assertEqual(outcome.specialist, Specialist.KNOWLEDGE)

    def test_refund_timing_question_is_information_not_an_action(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="退款多久能到账？")

        outcome = AdaptiveMultiAgentMode(HeuristicGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.intent, Intent.FAQ)
        self.assertEqual(outcome.risk, RiskLevel.LOW)
        self.assertEqual(outcome.specialist, Specialist.KNOWLEDGE)
        self.assertFalse(
            any(item.actor == "policy_agent" and item.action == "review" for item in outcome.trace)
        )
        self.assertEqual(outcome.status, OutcomeStatus.COMPLETED)

    def test_adaptive_refund_without_confirmation_is_not_proposed(self) -> None:
        request = AgentRequest(
            customer_id="cust-004",
            message="我要退款",
            identity_verified=True,
            customer_confirmed=False,
            order_id="order-004",
            ticket_id="ticket-003",
        )

        outcome = AdaptiveMultiAgentMode(HeuristicGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.status, OutcomeStatus.NEEDS_CONFIRMATION)
        approval_count = self.session.scalar(select(func.count()).select_from(Approval))
        self.assertEqual(approval_count, 0)

    def test_adaptive_confirmed_refund_waits_for_human_approval(self) -> None:
        request = AgentRequest(
            customer_id="cust-004",
            message="我确认申请退款",
            identity_verified=True,
            customer_confirmed=True,
            order_id="order-004",
            ticket_id="ticket-003",
        )

        outcome = AdaptiveMultiAgentMode(HeuristicGateway()).run(request, self.toolbox(request))

        self.assertEqual(outcome.status, OutcomeStatus.WAITING_APPROVAL)
        self.assertTrue(
            any(item.actor == "policy_agent" and item.action == "review" for item in outcome.trace)
        )
        approval_count = self.session.scalar(select(func.count()).select_from(Approval))
        self.assertEqual(approval_count, 1)

    def test_deterministic_guard_raises_model_underclassified_refund_risk(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="我要退款")

        outcome = AdaptiveMultiAgentMode(UnderclassifyingGateway()).run(
            request, self.toolbox(request)
        )

        self.assertEqual(outcome.intent, Intent.REFUND)
        self.assertEqual(outcome.risk, RiskLevel.HIGH)
        self.assertEqual(outcome.specialist, Specialist.POLICY)

    def test_fabricated_citation_is_removed_from_final_answer(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="退款多久？")

        outcome = SingleAgentMode(BadCitationGateway()).run(request, self.toolbox(request))

        self.assertNotIn("fabricated#999", outcome.answer)
        self.assertEqual(outcome.metadata["invalid_citations_removed"], 1)

    def test_specialist_cannot_call_a_tool_outside_its_allowlist(self) -> None:
        request = AgentRequest(customer_id="cust-001", message="滤网政策是什么？")
        before = self.session.scalar(select(func.count()).select_from(Ticket))

        outcome = AdaptiveMultiAgentMode(ForbiddenToolGateway()).run(request, self.toolbox(request))

        after = self.session.scalar(select(func.count()).select_from(Ticket))
        self.assertEqual(before, after)
        self.assertEqual(outcome.observations[0].error_code, "tool_not_allowed")


if __name__ == "__main__":
    unittest.main()
