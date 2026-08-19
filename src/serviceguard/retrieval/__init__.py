"""检索层：负责知识加载、切块、关键词/向量召回、融合和证据生成。"""

from serviceguard.retrieval.loader import load_markdown_documents, split_markdown_documents
from serviceguard.retrieval.models import KnowledgeChunk, KnowledgeDocument, SearchHit
from serviceguard.retrieval.service import KnowledgeRetriever

__all__ = [
    "KnowledgeChunk",
    "KnowledgeDocument",
    "KnowledgeRetriever",
    "SearchHit",
    "load_markdown_documents",
    "split_markdown_documents",
]
