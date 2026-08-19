"""加载 Markdown 知识库，并按标题层级进行可复现的切块。"""

from __future__ import annotations

import re
from pathlib import Path

from serviceguard.retrieval.models import KnowledgeChunk, KnowledgeDocument

# 同时捕获井号数量和标题文字：井号数量就是 Markdown 标题级别。
HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def load_markdown_documents(directory: Path) -> list[KnowledgeDocument]:
    """按文件名排序加载目录中的非空 Markdown，保证每次顺序一致。"""

    if not directory.is_dir():
        raise FileNotFoundError(f"knowledge directory does not exist: {directory}")

    documents: list[KnowledgeDocument] = []
    for path in sorted(directory.glob("*.md")):
        content = path.read_text(encoding="utf-8").strip()
        if not content:
            continue
        # 第一条 Markdown 标题作为文档标题；没有标题时退回文件名。
        first_heading = next(
            (
                match.group(2).strip()
                for line in content.splitlines()
                if (match := HEADING_PATTERN.match(line))
            ),
            path.stem,
        )
        documents.append(
            KnowledgeDocument(
                source=path.name,
                title=first_heading,
                content=content,
                metadata={"path": str(path), "characters": len(content)},
            )
        )

    if not documents:
        raise ValueError("knowledge directory contains no non-empty Markdown files")
    return documents


def _sections(document: KnowledgeDocument) -> list[tuple[str, str]]:
    """把文档整理成“完整标题路径 + 正文”片段。"""

    # headings 保存当前标题栈，例如“售后政策 > 退款条件”。
    headings: list[tuple[int, str]] = []
    current_lines: list[str] = []
    sections: list[tuple[str, str]] = []

    def flush() -> None:
        """遇到新标题时，保存上一个标题下已经积累的正文。"""

        text = "\n".join(current_lines).strip()
        if text:
            heading = " > ".join(item[1] for item in headings) or document.title
            sections.append((heading, text))
        current_lines.clear()

    for line in document.content.splitlines():
        match = HEADING_PATTERN.match(line)
        if match:
            flush()
            level = len(match.group(1))
            heading_text = match.group(2).strip()
            # 删除同级和更深层标题，再把当前标题压入标题栈。
            headings[:] = [item for item in headings if item[0] < level]
            headings.append((level, heading_text))
        else:
            current_lines.append(line)
    flush()
    return sections


def _split_long_text(text: str, *, max_chars: int, overlap: int) -> list[str]:
    """优先按段落切长文本，必要时硬切，并保留少量重叠上下文。"""

    if len(text) <= max_chars:
        return [text]

    paragraphs = [item.strip() for item in re.split(r"\n\s*\n", text) if item.strip()]
    pieces: list[str] = []
    current = ""
    for paragraph in paragraphs:
        # 单个段落已超限时无法按段落切，只能按字符窗口切分。
        if len(paragraph) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            start = 0
            while start < len(paragraph):
                end = min(start + max_chars, len(paragraph))
                pieces.append(paragraph[start:end])
                if end == len(paragraph):
                    break
                start = max(end - overlap, start + 1)
            continue

        candidate = f"{current}\n\n{paragraph}".strip()
        if current and len(candidate) > max_chars:
            pieces.append(current)
            # 把上一块尾部复制到新块，减少答案落在边界上而检索不到的概率。
            available_for_tail = max(max_chars - len(paragraph) - 2, 0)
            tail_size = min(overlap, available_for_tail)
            tail = current[-tail_size:].lstrip() if tail_size else ""
            current = f"{tail}\n\n{paragraph}".strip()
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def split_markdown_documents(
    documents: list[KnowledgeDocument],
    *,
    max_chars: int = 700,
    overlap: int = 80,
) -> list[KnowledgeChunk]:
    """将文档批量转换为带稳定编号和位置信息的知识块。"""

    if max_chars < 100:
        raise ValueError("max_chars must be at least 100")
    if overlap < 0 or overlap >= max_chars:
        raise ValueError("overlap must be non-negative and smaller than max_chars")

    chunks: list[KnowledgeChunk] = []
    for document in documents:
        pending: list[tuple[str, str]] = []
        for heading, section_text in _sections(document):
            for piece in _split_long_text(section_text, max_chars=max_chars, overlap=overlap):
                pending.append((heading, piece))

        # 先得到总数，再创建 chunk，确保每块都能记录 total_in_source。
        total = len(pending)
        for index, (heading, piece) in enumerate(pending):
            chunks.append(
                KnowledgeChunk(
                    id=f"{document.source}#chunk-{index:03d}",
                    source=document.source,
                    title=document.title,
                    heading=heading,
                    text=f"{heading}\n{piece}".strip(),
                    index=index,
                    total_in_source=total,
                )
            )
    return chunks
