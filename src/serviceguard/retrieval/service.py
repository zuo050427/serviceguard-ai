"""组合多种检索索引，返回可追溯的命中结果，而不是拼接好的提示词。"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from serviceguard.retrieval.lexical import BM25Index, HeadingIndex
from serviceguard.retrieval.models import KnowledgeChunk, SearchHit


class SearchIndex(Protocol):
    """所有检索器需要实现的最小接口，便于替换和测试。"""

    def search(self, query: str, *, top_k: int = 20) -> list[SearchHit]:
        """返回与查询最相关的前 top_k 条命中。"""
        ...


def reciprocal_rank_fusion(
    result_sets: Iterable[tuple[str, list[SearchHit]]], *, rrf_k: int = 60
) -> list[SearchHit]:
    """使用 RRF 融合多个排名，不要求不同检索器的分数处于同一尺度。"""

    if rrf_k < 1:
        raise ValueError("rrf_k must be positive")
    scores: dict[str, float] = {}
    chunks: dict[str, KnowledgeChunk] = {}
    ranks: dict[str, dict[str, int]] = {}
    # 某知识块在任何一路排名越靠前，累加到的 1/(k+rank) 就越大。
    for index_name, results in result_sets:
        for rank, result in enumerate(results, start=1):
            chunk_id = result.chunk.id
            chunks[chunk_id] = result.chunk
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (rrf_k + rank)
            ranks.setdefault(chunk_id, {})[index_name] = rank
    ordered_ids = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))
    return [
        SearchHit(chunk=chunks[chunk_id], score=scores[chunk_id], ranks=ranks[chunk_id])
        for chunk_id in ordered_ids
    ]


def diversify_sources(
    hits: list[SearchHit], *, top_k: int, max_per_source: int = 2
) -> list[SearchHit]:
    """限制同一知识文件入选数量，防止前几条证据全部来自一个来源。"""

    if top_k < 1 or max_per_source < 1:
        raise ValueError("top_k and max_per_source must be positive")
    selected: list[SearchHit] = []
    counts: dict[str, int] = {}
    for hit in hits:
        if counts.get(hit.chunk.source, 0) >= max_per_source:
            continue
        selected.append(hit)
        counts[hit.chunk.source] = counts.get(hit.chunk.source, 0) + 1
        if len(selected) == top_k:
            break
    return selected


class KnowledgeRetriever:
    """知识检索总入口：召回候选、融合排名，再做来源去重。"""

    def __init__(
        self,
        chunks: list[KnowledgeChunk],
        *,
        dense_index: SearchIndex | None = None,
        candidate_k: int = 20,
        max_per_source: int = 1,
        include_heading: bool = True,
        include_bm25: bool = True,
    ) -> None:
        """根据参数启用 BM25、标题索引和可选向量索引。"""

        if dense_index is None and not include_bm25 and not include_heading:
            raise ValueError("retriever requires at least one search index")
        self.chunks = chunks
        self.bm25 = BM25Index(chunks)
        self.heading = HeadingIndex(chunks)
        self.dense = dense_index
        self.candidate_k = candidate_k
        self.max_per_source = max_per_source
        self.include_heading = include_heading
        self.include_bm25 = include_bm25

    @property
    def strategy_name(self) -> str:
        """返回当前检索组合名称，供评测报告记录。"""

        names: list[str] = []
        if self.include_bm25:
            names.append("bm25")
        if self.include_heading:
            names.append("heading")
        if self.dense is not None:
            names.insert(0, "dense")
        return "_".join([*names, "rrf"])

    def search(self, query: str, *, top_k: int = 5) -> list[SearchHit]:
        """执行各路检索，RRF 融合后返回来源多样的结果。"""

        if not query.strip():
            raise ValueError("query cannot be empty")
        if not 1 <= top_k <= 20:
            raise ValueError("top_k must be between 1 and 20")

        # 每一路结果都带索引名称，融合后仍能解释每条证据来自哪一路。
        result_sets: list[tuple[str, list[SearchHit]]] = []
        if self.include_bm25:
            result_sets.append(("bm25", self.bm25.search(query, top_k=self.candidate_k)))
        if self.include_heading:
            result_sets.append(("heading", self.heading.search(query, top_k=self.candidate_k)))
        if self.dense is not None:
            result_sets.append(("dense", self.dense.search(query, top_k=self.candidate_k)))
        fused = reciprocal_rank_fusion(result_sets)
        return diversify_sources(
            fused,
            top_k=top_k,
            max_per_source=self.max_per_source,
        )
