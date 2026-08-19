"""检索单元测试：覆盖切词、切块、BM25、向量适配、RRF 融合和来源多样化。"""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.retrieval.dense import SentenceTransformerIndex
from serviceguard.retrieval.lexical import BM25Index, tokenize
from serviceguard.retrieval.loader import load_markdown_documents, split_markdown_documents
from serviceguard.retrieval.models import KnowledgeChunk, SearchHit
from serviceguard.retrieval.service import diversify_sources, reciprocal_rank_fusion


def make_chunk(identifier: str, source: str, text: str) -> KnowledgeChunk:
    """用最少字段创建测试知识块，减少各测试重复准备代码。"""

    return KnowledgeChunk(
        id=identifier,
        source=source,
        title=source,
        heading=source,
        text=text,
        index=0,
        total_in_source=1,
    )


class RetrievalTests(unittest.TestCase):
    def test_markdown_loader_preserves_heading_and_source(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "policy.md"
            path.write_text(
                "# 退换货政策\n\n## 退款时效\n\n验收后 3-5 个工作日退款。",
                encoding="utf-8",
            )
            documents = load_markdown_documents(Path(temp_dir))
            chunks = split_markdown_documents(documents, max_chars=200, overlap=20)

        self.assertEqual(documents[0].title, "退换货政策")
        self.assertEqual(chunks[0].source, "policy.md")
        self.assertIn("退款时效", " ".join(chunk.heading for chunk in chunks))
        self.assertTrue(all(chunk.id.startswith("policy.md#chunk-") for chunk in chunks))

    def test_tokenizer_normalizes_model_names_and_chinese_bigrams(self) -> None:
        self.assertEqual(tokenize("Pro X3 滤网"), ["pro", "x3", "滤网"])

    def test_bm25_finds_exact_product_and_policy_terms(self) -> None:
        filter_chunk = make_chunk("filter#0", "滤网.md", "Pro X3 原厂滤网更换周期")
        group_chunk = make_chunk("group#0", "团购.md", "企业批量采购和对公付款")
        index = BM25Index([filter_chunk, group_chunk])

        results = index.search("Pro X3 滤网多久更换", top_k=1)

        self.assertEqual(results[0].chunk.source, "滤网.md")

    def test_dense_adapter_can_be_verified_without_downloading_a_model(self) -> None:
        import numpy as np

        class FakeEmbeddingModel:
            def encode(self, texts, **kwargs):
                del kwargs
                return np.asarray(
                    [[1.0, 0.0] if "退款" in text else [0.0, 1.0] for text in texts],
                    dtype=float,
                )

        refund = make_chunk("refund", "退款.md", "退款到账时间")
        wifi = make_chunk("wifi", "网络.md", "WiFi 配网步骤")
        index = SentenceTransformerIndex([refund, wifi], model=FakeEmbeddingModel())

        results = index.search("退款需要几天", top_k=1)

        self.assertEqual(results[0].chunk.source, "退款.md")

    def test_rrf_rewards_a_chunk_returned_by_multiple_indexes(self) -> None:
        shared = make_chunk("shared", "退货.md", "退货条件")
        dense_only = make_chunk("dense", "物流.md", "物流时间")
        keyword_only = make_chunk("keyword", "退款.md", "退款时效")

        fused = reciprocal_rank_fusion(
            [
                (
                    "dense",
                    [
                        SearchHit(dense_only, 0.9),
                        SearchHit(shared, 0.8),
                    ],
                ),
                (
                    "bm25",
                    [
                        SearchHit(keyword_only, 9.0),
                        SearchHit(shared, 8.0),
                    ],
                ),
            ]
        )

        self.assertEqual(fused[0].chunk.id, "shared")
        self.assertEqual(fused[0].ranks, {"dense": 2, "bm25": 2})

    def test_source_diversification_prevents_one_document_from_crowding_results(self) -> None:
        hits = [
            SearchHit(make_chunk(f"a-{index}", "A.md", str(index)), 1.0 - index / 10)
            for index in range(3)
        ]
        hits.extend(
            [
                SearchHit(make_chunk("b", "B.md", "b"), 0.6),
                SearchHit(make_chunk("c", "C.md", "c"), 0.5),
            ]
        )

        diversified = diversify_sources(hits, top_k=4, max_per_source=2)

        self.assertEqual(
            [hit.chunk.source for hit in diversified], ["A.md", "A.md", "B.md", "C.md"]
        )


if __name__ == "__main__":
    unittest.main()
