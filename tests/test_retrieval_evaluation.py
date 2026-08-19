"""检索评测测试：用可控假检索器验证指标和失败案例统计，而非测试真实模型。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.evaluation.retrieval import RetrievalCase, evaluate_retriever
from serviceguard.retrieval.models import KnowledgeChunk, SearchHit


class FakeRetriever:
    """按预设来源返回结果，使 Recall/MRR/NDCG 的期望值可以精确计算。"""

    strategy_name = "fake"

    def __init__(self, sources: list[str]) -> None:
        self.sources = sources

    def search(self, query: str, *, top_k: int = 5) -> list[SearchHit]:
        return [
            SearchHit(
                chunk=KnowledgeChunk(
                    id=f"{source}#chunk-000",
                    source=source,
                    title=source,
                    heading=source,
                    text=query,
                    index=0,
                    total_in_source=1,
                ),
                score=1.0 / rank,
            )
            for rank, source in enumerate(self.sources[:top_k], start=1)
        ]


class RetrievalEvaluationTests(unittest.TestCase):
    def test_source_level_metrics_are_reproducible(self) -> None:
        cases = [
            RetrievalCase(
                id="Q1",
                question="退款多久？",
                relevant_docs=("policy.md", "faq.md"),
                question_type="factoid",
                difficulty="easy",
            )
        ]

        report = evaluate_retriever(
            FakeRetriever(["policy.md", "other.md", "faq.md"]),
            cases,
            top_k=3,
        )

        self.assertEqual(report["summary"]["recall@3"], 1.0)
        self.assertEqual(report["summary"]["precision@3"], 0.6667)
        self.assertEqual(report["summary"]["mrr"], 1.0)
        self.assertEqual(report["failed_recall_cases"], [])


if __name__ == "__main__":
    unittest.main()
