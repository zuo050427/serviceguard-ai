"""知识库与检索模块共用的数据对象，不依赖任何具体检索框架。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from serviceguard.domain.models import EvidenceRef


@dataclass(frozen=True)
class KnowledgeDocument:
    """从一个 Markdown 文件加载出来的完整知识文档。"""

    source: str
    title: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """拒绝缺少来源或正文的知识文档。"""

        # 空文档无法参与检索，因此在进入切块流程前就拒绝它。
        if not self.source.strip() or not self.content.strip():
            raise ValueError("knowledge document requires source and content")


@dataclass(frozen=True)
class KnowledgeChunk:
    """文档切分后的最小检索单元，并保留原文位置。"""

    id: str
    source: str
    title: str
    heading: str
    text: str
    index: int
    total_in_source: int

    def __post_init__(self) -> None:
        """校验必要字段和当前块在原文中的合法位置。"""

        # index 从 0 开始，必须落在当前文档实际切块数量以内。
        if not self.id.strip() or not self.source.strip() or not self.text.strip():
            raise ValueError("knowledge chunk requires id, source and text")
        if self.index < 0 or self.total_in_source < 1 or self.index >= self.total_in_source:
            raise ValueError("invalid chunk position")

    def as_evidence(self, *, max_excerpt_chars: int = 320) -> EvidenceRef:
        """把命中的知识块转换为 Agent 最终回答可引用的证据。"""

        # 合并换行能让前端显示更紧凑；截断可防止证据撑大模型上下文。
        excerpt = " ".join(self.text.split())[:max_excerpt_chars]
        return EvidenceRef(source_type="knowledge", source_id=self.id, excerpt=excerpt)


@dataclass(frozen=True)
class SearchHit:
    """一次检索命中：包含知识块、融合分数及各索引排名。"""

    chunk: KnowledgeChunk
    score: float
    ranks: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """检索分数必须非负，便于排序和指标解释。"""

        if self.score < 0:
            raise ValueError("search score cannot be negative")
