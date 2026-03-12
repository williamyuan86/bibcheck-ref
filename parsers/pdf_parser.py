"""PDF 参考文献提取器。

从 PDF 文件的参考文献章节提取引用信息。
"""

from __future__ import annotations

import re
from typing import List, Optional

from bibcheck.models import RawReference


def parse_pdf_file(file_path: str) -> List[RawReference]:
    """从 PDF 文件中提取参考文献。

    策略：
    1. 用 pdfplumber 提取全文
    2. 定位 References / Bibliography 章节
    3. 用正则匹配各条引用
    """
    try:
        import pdfplumber
    except ImportError:
        raise ImportError(
            "PDF 解析需要 pdfplumber。请安装: pip install pdfplumber"
        )

    text = ""
    with pdfplumber.open(file_path) as pdf:
        # 提取所有页面文本
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"

    if not text.strip():
        return []

    return _extract_references_from_text(text)


def _extract_references_from_text(text: str) -> List[RawReference]:
    """从文本中提取参考文献。"""
    # 定位参考文献章节
    ref_section = _find_reference_section(text)
    if not ref_section:
        ref_section = text  # fallback: 尝试整篇文本

    # 尝试多种常见引用格式
    refs = _parse_numbered_refs(ref_section)
    if not refs:
        refs = _parse_author_year_refs(ref_section)

    return refs


def _find_reference_section(text: str) -> Optional[str]:
    """定位参考文献章节。"""
    patterns = [
        r"(?i)\n\s*(?:References|Bibliography|REFERENCES|BIBLIOGRAPHY|参考文献)\s*\n",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return text[match.end():]
    return None


def _parse_numbered_refs(text: str) -> List[RawReference]:
    """解析编号格式的引用: [1] Author, "Title", ..."""
    # 匹配 [1], [2], ... 分割的引用
    entries = re.split(r"\n\s*\[(\d+)\]\s*", text)

    refs = []
    # entries: ['prefix', '1', 'content1', '2', 'content2', ...]
    for i in range(1, len(entries) - 1, 2):
        num = entries[i]
        content = entries[i + 1].strip()
        if not content or len(content) < 10:
            continue

        ref = _parse_single_ref(f"pdf_ref_{num}", content)
        if ref:
            refs.append(ref)

    return refs


def _parse_author_year_refs(text: str) -> List[RawReference]:
    """解析作者-年份格式的引用。"""
    # 按空行分割段落
    paragraphs = re.split(r"\n\s*\n", text)

    refs = []
    for idx, para in enumerate(paragraphs):
        para = para.strip()
        if not para or len(para) < 20:
            continue
        # 检查是否像引用（包含年份）
        if re.search(r"\b(19|20)\d{2}\b", para):
            ref = _parse_single_ref(f"pdf_ref_{idx}", para)
            if ref:
                refs.append(ref)

    return refs


def _parse_single_ref(cite_key: str, text: str) -> Optional[RawReference]:
    """尝试从一段文本中提取引用信息。"""
    text = text.strip()

    # 提取年份
    year = None
    year_match = re.search(r"\b((?:19|20)\d{2})\b", text)
    if year_match:
        year = int(year_match.group(1))

    # 尝试提取标题（通常在引号中，或在作者和期刊之间）
    title = ""

    # 方式1: 引号中的标题 "Title" 或 ``Title''
    title_match = re.search(r'[""``]([^""\'\']+)[""\'\'"]', text)
    if title_match:
        title = title_match.group(1).strip()

    # 方式2: 句号分割，第二段通常是标题
    if not title:
        parts = re.split(r"\.\s+", text, maxsplit=3)
        if len(parts) >= 2:
            candidate = parts[1].strip()
            if len(candidate) > 10:
                title = candidate

    if not title:
        return None

    # 提取作者（标题前的部分）
    authors = []
    if title in text:
        author_part = text[:text.index(title)].strip().rstrip(".,\"'(")
        if author_part:
            # 按逗号和 "and" 分割
            author_names = re.split(r",\s*|\s+and\s+", author_part)
            authors = [a.strip() for a in author_names if a.strip() and len(a.strip()) > 1]

    return RawReference(
        cite_key=cite_key,
        title=title,
        authors=authors[:10],  # 限制作者数量
        year=year,
        entry_type="misc",
    )
