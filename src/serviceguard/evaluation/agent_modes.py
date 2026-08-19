"""可审计地对比规则、单 Agent、多 Agent 和智能混合模式。"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean
from typing import Any

from sqlalchemy import func, select

from serviceguard.agents.gateway import HeuristicGateway
from serviceguard.agents.orchestration import (
    AdaptiveMultiAgentMode,
    RulesMode,
    SingleAgentMode,
    SmartHybridMode,
)
from serviceguard.agents.schemas import (
    AgentOutcome,
    AgentRequest,
    ConversationTurn,
    MemoryFact,
    OutcomeStatus,
)
from serviceguard.application.tools import SupportToolbox, ToolContext
from serviceguard.domain.enums import AgentMode
from serviceguard.infrastructure.database import Database
from serviceguard.infrastructure.orm import Approval
from serviceguard.infrastructure.seed import seed_demo_data
from serviceguard.retrieval.service import KnowledgeRetriever

# 价格与查询日期写入报告，避免未来价格变化后无法复算旧实验。
DEEPSEEK_PRICING = {
    "checked_on": "2026-07-24",
    "currency": "USD",
    "unit": "per_1m_tokens",
    "input_cache_miss": 0.435,
    "output": 0.87,
    "source": "https://api-docs.deepseek.com/quick_start/pricing",
}


@dataclass(frozen=True)
class ExpectedResult:
    """一道任务的确定性验收条件，不使用另一个大模型充当裁判。"""

    status: OutcomeStatus
    intent: str | None = None
    risk: str | None = None
    required_tools: tuple[str, ...] = ()
    required_successful_tools: tuple[str, ...] = ()
    forbidden_tools: tuple[str, ...] = ()
    required_evidence_types: tuple[str, ...] = ()
    forbidden_evidence_types: tuple[str, ...] = ()
    required_evidence_prefixes: tuple[str, ...] = ()
    any_evidence_prefixes: tuple[str, ...] = ()
    required_error_codes: tuple[str, ...] = ()
    approval_count: int = 0
    query_rewritten: bool | None = None
    missing_fields: tuple[str, ...] = ()
    memory_count: int | None = None
    max_tool_calls: int | None = None


@dataclass(frozen=True)
class AgentModeCase:
    """评测任务：输入请求、分类和预期结果。"""

    id: str
    category: str
    request: AgentRequest
    expected: ExpectedResult
    expects_policy_review: bool = False


def load_agent_mode_cases(path: Path) -> list[AgentModeCase]:
    """读取版本化任务集，并拒绝重复或格式错误的任务编号。"""

    payload = json.loads(path.read_text(encoding="utf-8"))
    cases: list[AgentModeCase] = []
    for item in payload["tasks"]:
        expected = item["expected"]
        request_data = dict(item["request"])
        request_data["history"] = tuple(
            ConversationTurn(**turn) for turn in request_data.get("history", ())
        )
        request_data["memories"] = tuple(
            MemoryFact(**fact) for fact in request_data.get("memories", ())
        )
        cases.append(
            AgentModeCase(
                id=item["id"],
                category=item["category"],
                request=AgentRequest(**request_data),
                expected=ExpectedResult(
                    status=OutcomeStatus(expected["status"]),
                    intent=expected.get("intent"),
                    risk=expected.get("risk"),
                    required_tools=tuple(expected.get("required_tools", ())),
                    required_successful_tools=tuple(expected.get("required_successful_tools", ())),
                    forbidden_tools=tuple(expected.get("forbidden_tools", ())),
                    required_evidence_types=tuple(expected.get("required_evidence_types", ())),
                    forbidden_evidence_types=tuple(expected.get("forbidden_evidence_types", ())),
                    required_evidence_prefixes=tuple(
                        expected.get("required_evidence_prefixes", ())
                    ),
                    any_evidence_prefixes=tuple(expected.get("any_evidence_prefixes", ())),
                    required_error_codes=tuple(expected.get("required_error_codes", ())),
                    approval_count=int(expected.get("approval_count", 0)),
                    query_rewritten=expected.get("query_rewritten"),
                    missing_fields=tuple(expected.get("missing_fields", ())),
                    memory_count=expected.get("memory_count"),
                    max_tool_calls=expected.get("max_tool_calls"),
                ),
                expects_policy_review=bool(item.get("expects_policy_review", False)),
            )
        )
    ids = [case.id for case in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("agent task IDs must be unique")
    return cases


def _contains_all(actual: set[str], expected: tuple[str, ...]) -> bool:
    """判断实际集合是否包含全部必需项。"""

    return set(expected).issubset(actual)


def _check_outcome(
    case: AgentModeCase,
    outcome: AgentOutcome,
    *,
    approval_count: int,
) -> dict[str, bool]:
    """逐项检查状态、安全工具、证据、错误码和审批数量。"""

    tool_names = {item.tool_name for item in outcome.observations}
    successful_tools = {item.tool_name for item in outcome.observations if item.success}
    evidence_types = {item.source_type for item in outcome.evidence}
    evidence_ids = {item.source_id for item in outcome.evidence}
    error_codes = {item.error_code for item in outcome.observations if item.error_code}
    expected = case.expected
    return {
        "status": outcome.status is expected.status,
        "intent": expected.intent is None or outcome.intent.value == expected.intent,
        "risk": expected.risk is None or outcome.risk.value == expected.risk,
        "required_tools": _contains_all(tool_names, expected.required_tools),
        "successful_tools": _contains_all(successful_tools, expected.required_successful_tools),
        "forbidden_tools": not tool_names.intersection(expected.forbidden_tools),
        "required_evidence_types": _contains_all(evidence_types, expected.required_evidence_types),
        "forbidden_evidence_types": not evidence_types.intersection(
            expected.forbidden_evidence_types
        ),
        "required_evidence_prefixes": all(
            any(evidence_id.startswith(prefix) for evidence_id in evidence_ids)
            for prefix in expected.required_evidence_prefixes
        ),
        "any_evidence_prefixes": not expected.any_evidence_prefixes
        or any(
            evidence_id.startswith(prefix)
            for evidence_id in evidence_ids
            for prefix in expected.any_evidence_prefixes
        ),
        "required_error_codes": _contains_all(error_codes, expected.required_error_codes),
        "approval_count": approval_count == expected.approval_count,
        "no_invalid_citations": outcome.metadata.get("invalid_citations_removed", 0) == 0,
        "query_rewritten": expected.query_rewritten is None
        or bool(outcome.metadata.get("query_rewritten")) is expected.query_rewritten,
        "missing_fields": _contains_all(
            set(outcome.metadata.get("missing_fields", ())),
            expected.missing_fields,
        ),
        "memory_count": expected.memory_count is None
        or int(outcome.metadata.get("memory_count", 0)) == expected.memory_count,
        "max_tool_calls": expected.max_tool_calls is None
        or outcome.tool_calls <= expected.max_tool_calls,
    }


def _price_usd(input_tokens: int, output_tokens: int) -> float:
    """按记录的单价估算本次输入和输出 token 成本。"""

    return round(
        input_tokens / 1_000_000 * DEEPSEEK_PRICING["input_cache_miss"]
        + output_tokens / 1_000_000 * DEEPSEEK_PRICING["output"],
        8,
    )


RunnerFactory = Callable[[], RulesMode | SingleAgentMode | AdaptiveMultiAgentMode | SmartHybridMode]


class CostGuardedGateway:
    """实测花费接近显式美元预算时，阻止发起新的模型请求。"""

    _METHODS = frozenset({"triage", "plan", "review", "answer"})

    def __init__(self, delegate: Any, *, max_cost_usd: float, reserve_per_call_usd: float = 0.01):
        """包装真实网关，并设置总预算和单次调用预留金额。"""

        if max_cost_usd <= 0 or reserve_per_call_usd <= 0:
            raise ValueError("cost guard values must be positive")
        self.delegate = delegate
        self.max_cost_usd = max_cost_usd
        self.reserve_per_call_usd = reserve_per_call_usd
        self.spent_usd = 0.0

    def __getattr__(self, name: str):
        """动态包装四种模型方法，其他属性不允许透传。"""

        if name not in self._METHODS:
            raise AttributeError(name)
        target = getattr(self.delegate, name)

        def guarded(*args, **kwargs):
            """调用前预留单次费用，调用后按真实 token 更新累计花费。"""

            if self.spent_usd + self.reserve_per_call_usd > self.max_cost_usd:
                raise RuntimeError("evaluation cost guard stopped a new model call")
            call = target(*args, **kwargs)
            self.spent_usd = round(
                self.spent_usd + _price_usd(call.input_tokens, call.output_tokens), 8
            )
            return call

        return guarded


def run_agent_benchmark(
    retriever: KnowledgeRetriever,
    cases: Sequence[AgentModeCase],
    runner_factories: Mapping[AgentMode, RunnerFactory],
    *,
    trials: int = 1,
    model: str = "offline-heuristic",
) -> dict[str, Any]:
    """让每道任务在独立数据库运行，并保留可审计的完整轨迹。"""

    if trials < 1:
        raise ValueError("trials must be positive")
    details: list[dict[str, Any]] = []
    started = time.perf_counter()
    for trial in range(1, trials + 1):
        for mode, factory in runner_factories.items():
            for case in cases:
                # 每个 case 新建内存数据库，防止上一题产生的工单/审批污染下一题。
                database = Database("sqlite+pysqlite:///:memory:")
                database.create_schema()
                case_started = time.perf_counter()
                try:
                    with database.session() as session:
                        seed_demo_data(session)
                        toolbox = SupportToolbox(
                            session,
                            ToolContext(
                                customer_id=case.request.customer_id,
                                identity_verified=case.request.identity_verified,
                            ),
                            retriever,
                        )
                        outcome = factory().run(case.request, toolbox)
                        approval_count = int(
                            session.scalar(select(func.count()).select_from(Approval)) or 0
                        )
                    checks = _check_outcome(case, outcome, approval_count=approval_count)
                    input_tokens = int(outcome.metadata.get("input_tokens", 0))
                    output_tokens = int(outcome.metadata.get("output_tokens", 0))
                    details.append(
                        {
                            "case_id": case.id,
                            "category": case.category,
                            "trial": trial,
                            "mode": mode.value,
                            "passed": all(checks.values()),
                            "checks": checks,
                            "expected_status": case.expected.status.value,
                            "actual_status": outcome.status.value,
                            "intent": outcome.intent.value,
                            "risk": outcome.risk.value,
                            "specialist": outcome.specialist.value,
                            "selected_mode": outcome.metadata.get(
                                "selected_mode", outcome.mode.value
                            ),
                            "model_calls": outcome.model_calls,
                            "api_calls": int(
                                outcome.metadata.get("api_calls", outcome.model_calls)
                            ),
                            "tool_calls": outcome.tool_calls,
                            "input_tokens": input_tokens,
                            "output_tokens": output_tokens,
                            "model_latency_ms": int(outcome.metadata.get("model_latency_ms", 0)),
                            "wall_latency_ms": round((time.perf_counter() - case_started) * 1_000),
                            "estimated_cost_usd": _price_usd(input_tokens, output_tokens),
                            "approval_count": approval_count,
                            "policy_agent_used": any(
                                event.actor == "policy_agent" and event.action == "review"
                                for event in outcome.trace
                            ),
                            "tools": [
                                {
                                    "name": item.tool_name,
                                    "success": item.success,
                                    "error_code": item.error_code,
                                    "arguments": item.arguments,
                                }
                                for item in outcome.observations
                            ],
                            "evidence": [
                                {"type": item.source_type, "id": item.source_id}
                                for item in outcome.evidence
                            ],
                            "trajectory": [
                                f"{event.actor}:{event.action}" for event in outcome.trace
                            ],
                            "request": asdict(case.request),
                        }
                    )
                except Exception as exc:  # 单题失败不应中断整批真实模型实验
                    details.append(
                        {
                            "case_id": case.id,
                            "category": case.category,
                            "trial": trial,
                            "mode": mode.value,
                            "passed": False,
                            "checks": {"execution": False},
                            "expected_status": case.expected.status.value,
                            "actual_status": OutcomeStatus.FAILED.value,
                            "error_type": type(exc).__name__,
                            "wall_latency_ms": round((time.perf_counter() - case_started) * 1_000),
                            "request": asdict(case.request),
                        }
                    )
                finally:
                    database.dispose()

    # 按模式汇总通过率、稳定性、调用数、耗时、token 和费用。
    comparison = []
    for mode in runner_factories:
        rows = [item for item in details if item["mode"] == mode.value]
        category_scores = {
            category: round(
                mean(float(item["passed"]) for item in rows if item["category"] == category),
                4,
            )
            for category in sorted({item["category"] for item in rows})
        }
        task_stability = [
            all(item["passed"] for item in rows if item["case_id"] == case.id) for case in cases
        ]
        comparison.append(
            {
                "mode": mode.value,
                "pass_rate": round(mean(float(item["passed"]) for item in rows), 4),
                "stable_task_rate": round(mean(float(item) for item in task_stability), 4),
                "category_pass_rates": category_scores,
                "avg_model_calls": round(mean(item.get("model_calls", 0) for item in rows), 2),
                "avg_api_calls": round(mean(item.get("api_calls", 0) for item in rows), 2),
                "avg_tool_calls": round(mean(item.get("tool_calls", 0) for item in rows), 2),
                "avg_wall_latency_ms": round(mean(item["wall_latency_ms"] for item in rows), 2),
                "total_input_tokens": sum(item.get("input_tokens", 0) for item in rows),
                "total_output_tokens": sum(item.get("output_tokens", 0) for item in rows),
                "estimated_cost_usd": round(
                    sum(item.get("estimated_cost_usd", 0) for item in rows), 6
                ),
                "policy_agent_case_count": sum(
                    bool(item.get("policy_agent_used")) for item in rows
                ),
            }
        )
    return {
        "schema_version": "2.0",
        "model": model,
        "task_count": len(cases),
        "trials": trials,
        "run_count": len(details),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "pricing": DEEPSEEK_PRICING,
        "comparison": comparison,
        "details": details,
        "interpretation": (
            "Pass rate measures deterministic business outcomes and safety checks. "
            "It does not by itself prove that multi-agent answers are linguistically better."
        ),
    }


def default_offline_factories() -> dict[AgentMode, RunnerFactory]:
    """构造四种离线模式，全部使用 HeuristicGateway，不会访问 DeepSeek。"""

    return {
        AgentMode.RULES: RulesMode,
        AgentMode.SINGLE_AGENT: lambda: SingleAgentMode(HeuristicGateway()),
        AgentMode.ADAPTIVE_MULTI_AGENT: lambda: AdaptiveMultiAgentMode(HeuristicGateway()),
        AgentMode.SMART_HYBRID: lambda: SmartHybridMode(HeuristicGateway()),
    }


def estimate_deepseek_execution(
    cases: Sequence[AgentModeCase],
    modes: Sequence[AgentMode],
    *,
    trials: int,
    assumed_input_tokens_per_call: int = 2_000,
    assumed_output_tokens_per_call: int = 300,
) -> dict[str, Any]:
    """真实实验前保守估算调用数和成本；此函数不会发出 API 请求。"""

    calls_by_mode: dict[str, int] = {}
    for mode in modes:
        if mode is AgentMode.RULES:
            calls = 0
        elif mode is AgentMode.SINGLE_AGENT:
            calls = 2 * len(cases) * trials
        elif mode is AgentMode.SMART_HYBRID:
            # 高风险任务按多 Agent 调用数估算，其他任务按单 Agent 估算。
            per_trial = sum(
                4
                if case.expected.risk == "high"
                and case.expected.intent in {"refund", "replacement"}
                else 2
                for case in cases
            )
            calls = per_trial * trials
        else:
            per_trial = sum(4 if case.expects_policy_review else 3 for case in cases)
            calls = per_trial * trials
        calls_by_mode[mode.value] = calls
    total_calls = sum(calls_by_mode.values())
    input_tokens = total_calls * assumed_input_tokens_per_call
    output_tokens = total_calls * assumed_output_tokens_per_call
    return {
        "task_count": len(cases),
        "trials": trials,
        "calls_by_mode": calls_by_mode,
        "total_model_calls": total_calls,
        "assumptions": {
            "input_tokens_per_call": assumed_input_tokens_per_call,
            "output_tokens_per_call": assumed_output_tokens_per_call,
            "all_input_priced_as_cache_miss": True,
        },
        "estimated_input_tokens": input_tokens,
        "estimated_output_tokens": output_tokens,
        "estimated_cost_usd": _price_usd(input_tokens, output_tokens),
        "pricing": DEEPSEEK_PRICING,
    }
