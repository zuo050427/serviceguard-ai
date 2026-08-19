"""离线评测多轮改写、信息澄清、可信字段边界和受控长期记忆。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def main() -> int:
    """让四种模式运行同一组会话安全任务，并保存可复现报告。"""

    from serviceguard.evaluation.agent_modes import (
        default_offline_factories,
        load_agent_mode_cases,
        run_agent_benchmark,
    )
    from serviceguard.retrieval.loader import load_markdown_documents, split_markdown_documents
    from serviceguard.retrieval.service import KnowledgeRetriever

    cases = load_agent_mode_cases(PROJECT_ROOT / "evaluation" / "conversation_safety_tasks.json")
    documents = load_markdown_documents(PROJECT_ROOT / "knowledge_base")
    retriever = KnowledgeRetriever(split_markdown_documents(documents, max_chars=600, overlap=120))
    report = run_agent_benchmark(
        retriever,
        cases,
        default_offline_factories(),
        model="offline-heuristic",
    )
    report["suite"] = "conversation_safety"
    output = PROJECT_ROOT / "evaluation" / "conversation_safety_report.json"
    output.write_text(
        f"{json.dumps(report, ensure_ascii=False, indent=2)}\n",
        encoding="utf-8",
    )
    print(json.dumps(report["comparison"], ensure_ascii=False, indent=2))
    print(f"报告：{output}")
    return 0 if all(item["pass_rate"] == 1 for item in report["comparison"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
