"""可选的本地向量检索适配器，负责语义相似度召回。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from serviceguard.retrieval.models import KnowledgeChunk, SearchHit


class SentenceTransformerIndex:
    """延迟加载 embedding 模型，单纯导入模块不会下载或初始化模型。"""

    def __init__(
        self,
        chunks: list[KnowledgeChunk],
        *,
        model_name: str = "BAAI/bge-small-zh",
        model: Any | None = None,
        local_files_only: bool = False,
    ) -> None:
        """注入现成模型便于测试；未注入时才加载 sentence-transformers。"""

        if not chunks:
            raise ValueError("dense index requires at least one chunk")
        if model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError("sentence-transformers is required for dense retrieval") from exc
            model = SentenceTransformer(
                model_name,
                device="cpu",
                local_files_only=local_files_only,
            )
        self.model = model
        self.chunks = chunks
        # 文档向量只在建索引时计算一次。
        self.embeddings = self._encode([chunk.text for chunk in chunks])

    def _encode(self, texts: Sequence[str]):
        """把文本编码成单位向量，便于用点积计算余弦相似度。"""

        return self.model.encode(
            list(texts),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

    def search(self, query: str, *, top_k: int = 20) -> list[SearchHit]:
        """编码查询，和全部文档向量计算相似度后返回前 top_k 条。"""

        if not query.strip() or top_k < 1:
            return []
        query_embedding = self._encode([query])[0]
        # 两边均归一化后，矩阵点积就等价于余弦相似度。
        scores = self.embeddings @ query_embedding
        ranked = sorted(
            enumerate(scores), key=lambda item: (-float(item[1]), self.chunks[item[0]].id)
        )
        return [
            SearchHit(
                chunk=self.chunks[index],
                score=max(float(score), 0.0),
                ranks={"dense": rank},
            )
            for rank, (index, score) in enumerate(ranked[:top_k], start=1)
        ]
