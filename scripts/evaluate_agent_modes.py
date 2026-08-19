"""运行版本化 30 题 Agent 对照实验，或只生成 DeepSeek 成本预估。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def parse_args() -> argparse.Namespace:
    """定义命令行参数；真实调用必须同时提供开关和预算。"""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", choices=("offline", "deepseek"), default="offline")
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=("rules", "single_agent", "adaptive_multi_agent", "smart_hybrid"),
        default=("rules", "single_agent", "adaptive_multi_agent", "smart_hybrid"),
    )
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--task-limit", type=int)
    parser.add_argument(
        "--task-ids",
        nargs="+",
        help="Run specific task IDs, for example K001 P001 S003.",
    )
    parser.add_argument(
        "--execute-deepseek",
        action="store_true",
        help="Actually call DeepSeek. Without this flag, deepseek mode only writes a preflight.",
    )
    parser.add_argument(
        "--max-cost-usd",
        type=float,
        default=0,
        help="Required preflight budget when --execute-deepseek is used.",
    )
    parser.add_argument(
        "--assumed-input-tokens-per-call",
        type=int,
        default=2_000,
        help="Preflight assumption; keep the default until measured pilot data exists.",
    )
    parser.add_argument(
        "--assumed-output-tokens-per-call",
        type=int,
        default=300,
        help="Preflight assumption; keep the default until measured pilot data exists.",
    )
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> int:
    """筛选任务和模式，先估算成本，再选择离线或受预算保护的在线网关。"""

    from serviceguard.agents.gateway import DeepSeekGateway, HeuristicGateway
    from serviceguard.agents.orchestration import (
        AdaptiveMultiAgentMode,
        RulesMode,
        SingleAgentMode,
        SmartHybridMode,
    )
    from serviceguard.domain.enums import AgentMode
    from serviceguard.evaluation.agent_modes import (
        CostGuardedGateway,
        default_offline_factories,
        estimate_deepseek_execution,
        load_agent_mode_cases,
        run_agent_benchmark,
    )
    from serviceguard.retrieval.loader import load_markdown_documents, split_markdown_documents
    from serviceguard.retrieval.service import KnowledgeRetriever
    from serviceguard.settings import Settings

    args = parse_args()
    if args.trials < 1:
        raise SystemExit("--trials must be positive")
    if args.task_limit is not None and args.task_limit < 1:
        raise SystemExit("--task-limit must be positive")
    if args.assumed_input_tokens_per_call < 1 or args.assumed_output_tokens_per_call < 1:
        raise SystemExit("token assumptions must be positive")
    if args.task_limit and args.task_ids:
        raise SystemExit("--task-limit and --task-ids cannot be used together")

    cases = load_agent_mode_cases(PROJECT_ROOT / "evaluation" / "agent_tasks.json")
    if args.task_ids:
        requested_ids = set(args.task_ids)
        unknown_ids = requested_ids.difference(case.id for case in cases)
        if unknown_ids:
            raise SystemExit(f"unknown task IDs: {', '.join(sorted(unknown_ids))}")
        cases = [case for case in cases if case.id in requested_ids]
    if args.task_limit:
        cases = cases[: args.task_limit]
    modes = tuple(AgentMode(value) for value in args.modes)
    # 无论选择什么网关都先计算预估，报告与真实运行使用同一组任务。
    preflight = estimate_deepseek_execution(
        cases,
        modes,
        trials=args.trials,
        assumed_input_tokens_per_call=args.assumed_input_tokens_per_call,
        assumed_output_tokens_per_call=args.assumed_output_tokens_per_call,
    )

    # 只写 deepseek 不会调用 API；必须额外写 --execute-deepseek 才进入真实分支。
    if args.gateway == "deepseek" and not args.execute_deepseek:
        output = args.output or PROJECT_ROOT / "evaluation" / "deepseek_benchmark_preflight.json"
        output.write_text(
            f"{json.dumps(preflight, ensure_ascii=False, indent=2)}\n", encoding="utf-8"
        )
        print(json.dumps(preflight, ensure_ascii=False, indent=2))
        print("未调用 API。确认任务数、调用数和预算后，再添加 --execute-deepseek。")
        return 0

    documents = load_markdown_documents(PROJECT_ROOT / "knowledge_base")
    retriever = KnowledgeRetriever(split_markdown_documents(documents, max_chars=600, overlap=120))
    selected_factories = {
        mode: factory for mode, factory in default_offline_factories().items() if mode in modes
    }
    model = "offline-heuristic"

    if args.gateway == "deepseek":
        # 预算必须为正且不低于预估，否则在创建网关之前就退出。
        if args.max_cost_usd <= 0:
            raise SystemExit("真实评测必须显式设置正数 --max-cost-usd")
        if preflight["estimated_cost_usd"] > args.max_cost_usd:
            raise SystemExit(
                "预计费用 ${:.4f} 超过预算 ${:.4f}，未调用 API。".format(
                    preflight["estimated_cost_usd"], args.max_cost_usd
                )
            )
        load_dotenv(PROJECT_ROOT / ".env")
        settings = Settings.from_env()
        if not settings.llm_enabled:
            raise SystemExit("SERVICEGUARD_LLM_ENABLED 尚未开启，未调用 API。")
        gateway = CostGuardedGateway(
            DeepSeekGateway(
                api_key=settings.deepseek_api_key,
                model=settings.deepseek_model,
                base_url=settings.deepseek_base_url,
                thinking_enabled=False,
                max_output_tokens=1_000,
            ),
            max_cost_usd=args.max_cost_usd,
        )
        factories = {
            AgentMode.RULES: RulesMode,
            AgentMode.SINGLE_AGENT: lambda: SingleAgentMode(gateway),
            AgentMode.ADAPTIVE_MULTI_AGENT: lambda: AdaptiveMultiAgentMode(gateway),
            AgentMode.SMART_HYBRID: lambda: SmartHybridMode(gateway),
        }
        selected_factories = {mode: factories[mode] for mode in modes}
        model = settings.deepseek_model
    else:
        # 明确注入离线启发式网关，让读者能从 CLI 跟踪依赖来源。
        heuristic = HeuristicGateway()
        factories = {
            AgentMode.RULES: RulesMode,
            AgentMode.SINGLE_AGENT: lambda: SingleAgentMode(heuristic),
            AgentMode.ADAPTIVE_MULTI_AGENT: lambda: AdaptiveMultiAgentMode(heuristic),
            AgentMode.SMART_HYBRID: lambda: SmartHybridMode(heuristic),
        }
        selected_factories = {mode: factories[mode] for mode in modes}

    report = run_agent_benchmark(
        retriever,
        cases,
        selected_factories,
        trials=args.trials,
        model=model,
    )
    default_name = (
        "deepseek_agent_benchmark.json"
        if args.gateway == "deepseek"
        else "offline_agent_modes_report.json"
    )
    output = args.output or PROJECT_ROOT / "evaluation" / default_name
    output.write_text(f"{json.dumps(report, ensure_ascii=False, indent=2)}\n", encoding="utf-8")
    print(json.dumps(report["comparison"], ensure_ascii=False, indent=2))
    print(f"报告：{output}")
    return 0 if all(item["pass_rate"] == 1 for item in report["comparison"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
