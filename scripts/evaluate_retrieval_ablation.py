"""只加载一次本地向量模型，对比各检索组件组合的消融实验。"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def main() -> None:
    """依次评测 BM25、向量、RRF 和标题增强组合，并输出同表比较。"""

    from serviceguard.evaluation.retrieval import evaluate_retriever, load_retrieval_cases
    from serviceguard.retrieval.dense import SentenceTransformerIndex
    from serviceguard.retrieval.loader import load_markdown_documents, split_markdown_documents
    from serviceguard.retrieval.service import KnowledgeRetriever

    parser = argparse.ArgumentParser(description="Run retrieval component ablation")
    parser.add_argument("--knowledge-base", type=Path, default=PROJECT_ROOT / "knowledge_base")
    parser.add_argument(
        "--cases",
        type=Path,
        default=PROJECT_ROOT / "evaluation" / "retrieval_cases.json",
    )
    parser.add_argument("--model", default="BAAI/bge-small-zh")
    parser.add_argument("--model-label")
    parser.add_argument("--local-files-only", action="store_true")
    parser.add_argument("--max-per-source", type=int, default=1)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "evaluation" / "retrieval_ablation_report.json",
    )
    args = parser.parse_args()

    documents = load_markdown_documents(args.knowledge_base)
    chunks = split_markdown_documents(documents, max_chars=600, overlap=120)
    cases = load_retrieval_cases(args.cases)
    dense = SentenceTransformerIndex(
        chunks,
        model_name=args.model,
        local_files_only=args.local_files_only,
    )
    # 每个元组依次为：报告标签、向量索引、是否 BM25、是否标题索引。
    configurations = [
        ("bm25_only", None, True, False),
        ("dense_only", dense, False, False),
        ("dense_bm25_rrf", dense, True, False),
        ("dense_bm25_heading_rrf", dense, True, True),
    ]

    reports: dict[str, object] = {}
    comparison: list[dict[str, object]] = []
    for label, dense_index, include_bm25, include_heading in configurations:
        retriever = KnowledgeRetriever(
            chunks,
            dense_index=dense_index,
            include_bm25=include_bm25,
            include_heading=include_heading,
            max_per_source=args.max_per_source,
        )
        started = time.perf_counter()
        report = evaluate_retriever(retriever, cases, top_k=5)
        elapsed_ms = round((time.perf_counter() - started) * 1_000, 2)
        reports[label] = report
        comparison.append({"label": label, "evaluation_ms": elapsed_ms, **report["summary"]})

    payload = {
        "schema_version": "1.0",
        "model": args.model_label or args.model,
        "chunk_size": 600,
        "chunk_overlap": 120,
        "question_count": len(cases),
        "max_per_source": args.max_per_source,
        "comparison": comparison,
        "reports": reports,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}\n",
        encoding="utf-8",
    )
    print(json.dumps(comparison, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
