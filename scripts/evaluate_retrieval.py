"""运行离线检索评测，并可选保存包含每道题明细的 JSON 报告。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def main() -> None:
    """解析切块/索引参数，建立检索器并打印核心指标。"""

    from serviceguard.evaluation.retrieval import evaluate_retriever, load_retrieval_cases
    from serviceguard.retrieval.dense import SentenceTransformerIndex
    from serviceguard.retrieval.loader import load_markdown_documents, split_markdown_documents
    from serviceguard.retrieval.service import KnowledgeRetriever

    parser = argparse.ArgumentParser(description="Evaluate ServiceGuard knowledge retrieval")
    parser.add_argument(
        "--knowledge-base",
        type=Path,
        default=PROJECT_ROOT / "knowledge_base",
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=PROJECT_ROOT / "evaluation" / "retrieval_cases.json",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--dense", action="store_true")
    parser.add_argument("--model", default="BAAI/bge-small-zh")
    parser.add_argument("--local-files-only", action="store_true")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--chunk-size", type=int, default=600)
    parser.add_argument("--chunk-overlap", type=int, default=120)
    parser.add_argument("--max-per-source", type=int, default=1)
    parser.add_argument("--no-heading", action="store_true")
    parser.add_argument("--no-bm25", action="store_true")
    args = parser.parse_args()

    documents = load_markdown_documents(args.knowledge_base)
    chunks = split_markdown_documents(
        documents,
        max_chars=args.chunk_size,
        overlap=args.chunk_overlap,
    )
    # 只有显式传 --dense 才加载向量模型，默认 BM25 路径完全轻量。
    dense = (
        SentenceTransformerIndex(
            chunks,
            model_name=args.model,
            local_files_only=args.local_files_only,
        )
        if args.dense
        else None
    )
    retriever = KnowledgeRetriever(
        chunks,
        dense_index=dense,
        max_per_source=args.max_per_source,
        include_heading=not args.no_heading,
        include_bm25=not args.no_bm25,
    )
    report = evaluate_retriever(
        retriever,
        load_retrieval_cases(args.cases),
        top_k=args.top_k,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(f"{rendered}\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"failed_recall_cases={len(report['failed_recall_cases'])}")


if __name__ == "__main__":
    main()
