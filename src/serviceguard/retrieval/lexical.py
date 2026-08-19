"""轻量、确定性的 BM25 关键词检索，适合离线运行和单元测试。"""

from __future__ import annotations

import math
import re
from collections import Counter

from serviceguard.retrieval.models import KnowledgeChunk, SearchHit

# 一次匹配连续中文，或英文、数字、产品型号（如 SG-X1）。
SEGMENT_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+|[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*")


def tokenize(text: str) -> list[str]:
    """中文使用相邻双字切词，英文和型号则统一转为小写。"""

    tokens: list[str] = []
    for segment in SEGMENT_PATTERN.findall(text):
        # 不引入额外中文分词依赖；双字切分已能覆盖多数客服关键词。
        if all("\u3400" <= character <= "\u9fff" for character in segment):
            if len(segment) == 1:
                tokens.append(segment)
            else:
                tokens.extend(segment[index : index + 2] for index in range(len(segment) - 1))
        else:
            tokens.append(segment.lower())
    return tokens


class BM25Index:
    """预计算词频和逆文档频率，再按 BM25 公式对查询打分。"""

    def __init__(self, chunks: list[KnowledgeChunk], *, k1: float = 1.5, b: float = 0.75):
        """从知识块建立词频、文档长度和 IDF 索引。"""

        if not chunks:
            raise ValueError("BM25 index requires at least one chunk")
        self.chunks = chunks
        self.k1 = k1
        self.b = b
        # 建索引阶段只计算一次，后续每次查询可直接复用。
        self.term_frequencies = [Counter(tokenize(chunk.text)) for chunk in chunks]
        self.lengths = [sum(frequencies.values()) for frequencies in self.term_frequencies]
        self.average_length = sum(self.lengths) / len(self.lengths)
        document_frequencies: Counter[str] = Counter()
        for frequencies in self.term_frequencies:
            document_frequencies.update(frequencies.keys())
        count = len(chunks)
        self.idf = {
            term: math.log(1 + (count - frequency + 0.5) / (frequency + 0.5))
            for term, frequency in document_frequencies.items()
        }

    def search(self, query: str, *, top_k: int = 20) -> list[SearchHit]:
        """计算每个知识块与查询的 BM25 分数，并返回前 top_k 条。"""

        if not query.strip() or top_k < 1:
            return []
        query_frequencies = Counter(tokenize(query))
        scored: list[tuple[float, int]] = []
        for index, frequencies in enumerate(self.term_frequencies):
            score = 0.0
            length_ratio = self.lengths[index] / self.average_length
            for term, query_count in query_frequencies.items():
                term_frequency = frequencies.get(term, 0)
                if not term_frequency:
                    continue
                numerator = term_frequency * (self.k1 + 1)
                denominator = term_frequency + self.k1 * (1 - self.b + self.b * length_ratio)
                score += self.idf.get(term, 0.0) * numerator / denominator * query_count
            if score > 0:
                scored.append((score, index))
        # 分数相同时按稳定 id 排序，让评测结果可复现。
        scored.sort(key=lambda item: (-item[0], self.chunks[item[1]].id))
        return [
            SearchHit(chunk=self.chunks[index], score=score, ranks={"bm25": rank})
            for rank, (score, index) in enumerate(scored[:top_k], start=1)
        ]


class HeadingIndex:
    """只搜索文档标题和标题路径，用来提升主题词完全匹配的结果。"""

    def __init__(self, chunks: list[KnowledgeChunk]):
        """只为标题和标题路径建立轻量词频索引。"""

        self.chunks = chunks
        self.metadata_tokens = [
            Counter(tokenize(f"{chunk.title} {chunk.heading}")) for chunk in chunks
        ]

    def search(self, query: str, *, top_k: int = 20) -> list[SearchHit]:
        """按查询词与标题词的重合比例打分。"""

        query_tokens = Counter(tokenize(query))
        scored: list[tuple[float, int]] = []
        for index, tokens in enumerate(self.metadata_tokens):
            overlap = sum(min(count, tokens.get(term, 0)) for term, count in query_tokens.items())
            if overlap:
                score = overlap / max(sum(query_tokens.values()), 1)
                scored.append((score, index))
        scored.sort(key=lambda item: (-item[0], self.chunks[item[1]].id))
        return [
            SearchHit(chunk=self.chunks[index], score=score, ranks={"heading": rank})
            for rank, (score, index) in enumerate(scored[:top_k], start=1)
        ]
