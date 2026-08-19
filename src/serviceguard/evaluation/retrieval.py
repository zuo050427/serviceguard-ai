"""在文档来源层面对检索器进行可复现评测，计算 Recall、MRR、NDCG 等指标。"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean
from typing import Any

from serviceguard.retrieval.service import KnowledgeRetriever


@dataclass(frozen=True)
class RetrievalCase:
    """一道检索题及其人工标注的相关文档集合。"""

    id: str
    question: str
    relevant_docs: tuple[str, ...]
    question_type: str
    difficulty: str


def load_retrieval_cases(path: Path) -> list[RetrievalCase]:
    """从版本化 JSON 读取评测题，空题集会立即报错。"""

    payload = json.loads(path.read_text(encoding="utf-8"))
    cases = [
        RetrievalCase(
            id=item["id"],
            question=item["question"],
            relevant_docs=tuple(item["relevant_docs"]),
            question_type=item.get("type", "unknown"),
            difficulty=item.get("difficulty", "unknown"),
        )
        for item in payload["questions"]
    ]
    if not cases:
        raise ValueError("retrieval case file contains no questions")
    return cases


def _unique_sources(sources: list[str]) -> list[str]:
    """按首次出现顺序去除重复来源，避免同文档多个 chunk 重复计分。"""

    return list(dict.fromkeys(sources))


def _metrics(retrieved: list[str], relevant: tuple[str, ...], *, k: int) -> dict[str, float]:
    """计算前 k 个来源的召回率、精确率、命中率、MRR 和 NDCG。"""

    ranked = _unique_sources(retrieved)[:k]
    relevant_set = set(relevant)
    hits = [1 if source in relevant_set else 0 for source in ranked]
    hit_count = sum(hits)
    recall = hit_count / len(relevant_set)
    precision = hit_count / k
    # MRR 只关心第一条正确结果的位置，越靠前得分越高。
    reciprocal_rank = next((1.0 / rank for rank, hit in enumerate(hits, start=1) if hit), 0.0)
    # NDCG 对靠前命中给予更高权重，再除以理想排序得到 0～1 分。
    dcg = sum(hit / math.log2(rank + 1) for rank, hit in enumerate(hits, start=1))
    ideal_hits = min(len(relevant_set), k)
    ideal_dcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return {
        f"recall@{k}": recall,
        f"precision@{k}": precision,
        f"hit@{k}": 1.0 if hit_count else 0.0,
        "mrr": reciprocal_rank,
        f"ndcg@{k}": dcg / ideal_dcg if ideal_dcg else 0.0,
    }


def evaluate_retriever(
    retriever: KnowledgeRetriever,
    cases: list[RetrievalCase],
    *,
    top_k: int = 5,
) -> dict[str, Any]:
    """逐题运行检索，返回汇总指标、失败案例和完整明细。"""

    details: list[dict[str, Any]] = []
    for case in cases:
        hits = retriever.search(case.question, top_k=top_k)
        retrieved = [hit.chunk.source for hit in hits]
        metrics = _metrics(retrieved, case.relevant_docs, k=top_k)
        details.append(
            {
                **asdict(case),
                "relevant_docs": list(case.relevant_docs),
                "retrieved_sources": retrieved,
                "retrieved_chunks": [hit.chunk.id for hit in hits],
                "metrics": {key: round(value, 4) for key, value in metrics.items()},
            }
        )

    # 宏平均：每道题权重相同，不让某类题数量多就主导总分。
    metric_names = list(details[0]["metrics"])
    summary = {
        name: round(mean(item["metrics"][name] for item in details), 4) for name in metric_names
    }
    return {
        "schema_version": "1.0",
        "strategy": retriever.strategy_name,
        "question_count": len(cases),
        "top_k": top_k,
        "summary": summary,
        "failed_recall_cases": [
            {
                "id": item["id"],
                "question": item["question"],
                "expected": item["relevant_docs"],
                "retrieved": item["retrieved_sources"],
                "recall": item["metrics"][f"recall@{top_k}"],
            }
            for item in details
            if item["metrics"][f"recall@{top_k}"] < 1.0
        ],
        "details": details,
    }
