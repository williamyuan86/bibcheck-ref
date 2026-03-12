"""BibTeX 导出器。

从验证报告中导出干净的 BibTeX 文件：
- 只导出已验证的引用
- 用 API 返回的规范数据修正原始条目
- 支持多种导出格式（标准、精简、DBLP 官方）

cite_key 策略：
- .bib 输入 → 保留原始 cite_key（论文中 \\cite{key} 不需要改）
- PDF 输入  → 使用 DBLP key（如 DBLP:conf/nips/ZhengARX18），无 DBLP 则自动生成
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from bibcheck.models import VerificationReport, VerificationResult


# PDF 解析器生成的临时 key 前缀
_PDF_KEY_PREFIX = "pdf_ref_"


def _is_pdf_generated_key(cite_key: str) -> bool:
    """判断 cite_key 是否为 PDF 解析器自动生成的临时 key。"""
    return cite_key.startswith(_PDF_KEY_PREFIX)


def _extract_dblp_key(dblp_url: str) -> Optional[str]:
    """从 DBLP URL 提取 DBLP key 作为 cite_key。

    https://dblp.org/rec/conf/nips/ZhengARX18 → DBLP:conf/nips/ZhengARX18
    """
    match = re.search(r"dblp\.org/rec/(.+?)(?:\.html)?$", dblp_url)
    if match:
        return f"DBLP:{match.group(1)}"
    return None


def _resolve_cite_key(vr: VerificationResult) -> str:
    """决定最终的 cite_key。

    规则:
    1. 原始 key 不是 PDF 临时 key → 直接保留（.bib 输入的情况）
    2. 原始 key 是 PDF 临时 key + 有 DBLP 匹配 → 用 DBLP key
    3. 原始 key 是 PDF 临时 key + 无 DBLP → 自动生成 (author_year_firstword)
    """
    original_key = vr.reference.cite_key

    # 规则 1: .bib 输入，保留原始 key
    if not _is_pdf_generated_key(original_key):
        return original_key

    # 规则 2: PDF 输入 + DBLP 匹配 → 用 DBLP key
    if vr.best_match and vr.best_match.source == "dblp" and vr.best_match.url:
        dblp_key = _extract_dblp_key(vr.best_match.url)
        if dblp_key:
            return dblp_key

    # 规则 3: PDF 输入 + 无 DBLP → 自动生成
    ref = vr.reference
    match = vr.best_match
    authors = (match.authors if match else None) or ref.authors
    year = (match.year if match else None) or ref.year
    title = (match.title if match else None) or ref.title

    # 取第一作者姓氏
    first_author = ""
    if authors:
        name = authors[0]
        # "Xun Zheng" → "zheng", "Zheng, Xun" → "zheng"
        parts = re.split(r"[,\s]+", name)
        first_author = parts[-1].lower() if len(parts) == 2 else parts[0].lower()
        first_author = re.sub(r"[^a-z]", "", first_author)

    # 取标题第一个实词
    title_word = ""
    if title:
        stop_words = {"a", "an", "the", "on", "in", "for", "of", "and", "with", "to"}
        for word in re.findall(r"[a-zA-Z]+", title):
            if word.lower() not in stop_words and len(word) > 2:
                title_word = word.lower()
                break

    return f"{first_author}{year or ''}{title_word}"


def _format_author_bibtex(authors: List[str]) -> str:
    """将作者列表格式化为 BibTeX author 字段。"""
    if not authors:
        return ""
    cleaned = []
    for a in authors:
        # 清理 DBLP 的歧义后缀 (如 "Amit Sharma 0007")
        a = re.sub(r"\s+\d{4}$", "", a.strip())
        cleaned.append(a)
    return " and ".join(cleaned)


def _escape_bibtex(text: str) -> str:
    """转义 BibTeX 特殊字符。"""
    text = text.replace("&", r"\&")
    text = text.replace("%", r"\%")
    text = text.replace("#", r"\#")
    return text


def export_bibtex(
    report: VerificationReport,
    mode: str = "verified",
    use_api_data: bool = True,
    include_doi: bool = True,
    include_url: bool = False,
    include_dblp_fields: bool = False,
) -> str:
    """从验证报告导出 BibTeX。

    Args:
        report: 验证报告
        mode: 导出模式
            - "verified": 只导出已验证的（默认）
            - "verified_and_possible": 导出已验证 + 待确认的
            - "all": 导出所有（包含未找到的原始条目）
        use_api_data: True=用 API 返回的规范数据修正; False=保留原始 bib 条目
        include_doi: 是否包含 DOI 字段
        include_url: 是否包含 URL 字段（正式论文通常不需要）
        include_dblp_fields: 是否包含 biburl/bibsource 等 DBLP 元数据字段

    Returns:
        BibTeX 格式字符串
    """
    entries = []

    for vr in report.results:
        # 过滤
        if mode == "verified" and vr.status != "verified":
            continue
        if mode == "verified_and_possible" and vr.status == "not_found":
            continue

        if use_api_data and vr.best_match and vr.status == "verified":
            entry = _build_entry_from_api(vr, include_doi, include_url, include_dblp_fields)
        else:
            entry = _build_entry_from_original(vr, include_doi, include_url)

        entries.append(entry)

    return "\n\n".join(entries) + "\n"


def _build_entry_from_api(
    vr: VerificationResult,
    include_doi: bool,
    include_url: bool,
    include_dblp_fields: bool,
) -> str:
    """用 API 返回的规范数据构建 BibTeX 条目。"""
    ref = vr.reference
    match = vr.best_match
    cite_key = _resolve_cite_key(vr)

    # 决定 entry type
    entry_type = ref.entry_type
    venue = match.venue or ref.journal or ref.booktitle or ""
    venue_lower = venue.lower()

    # 根据 venue 推断正确的 entry type
    if any(kw in venue_lower for kw in ("proceedings", "conference", "workshop", "symposium")):
        entry_type = "inproceedings"
    elif any(kw in venue_lower for kw in ("journal", "transactions", "j.", "rev.", "corr")):
        entry_type = "article"
    elif "arxiv" in venue_lower or "corr" in venue_lower:
        entry_type = "article"

    # 构建字段
    fields = []
    fields.append(f"  author       = {{{_format_author_bibtex(match.authors or ref.authors)}}}")
    fields.append(f"  title        = {{{{{_escape_bibtex(match.title or ref.title)}}}}}")

    if entry_type == "inproceedings":
        fields.append(f"  booktitle    = {{{_escape_bibtex(venue)}}}")
    else:
        fields.append(f"  journal      = {{{_escape_bibtex(venue)}}}")

    year = match.year or ref.year
    if year:
        fields.append(f"  year         = {{{year}}}")

    # 保留原始条目的 volume/pages/number
    if ref.volume:
        fields.append(f"  volume       = {{{ref.volume}}}")
    if ref.number:
        fields.append(f"  number       = {{{ref.number}}}")
    if ref.pages:
        fields.append(f"  pages        = {{{ref.pages}}}")

    # DOI
    doi = match.doi or ref.doi
    if include_doi and doi:
        fields.append(f"  doi          = {{{doi}}}")

    # URL（正式论文一般不加）
    if include_url and match.url:
        url = match.url
        if not url.startswith("https://dblp.org"):
            fields.append(f"  url          = {{{url}}}")

    # DBLP 元数据
    if include_dblp_fields and match.source == "dblp" and match.url:
        fields.append(f"  biburl       = {{{match.url}}}")
        fields.append(f"  bibsource    = {{dblp computer science bibliography, https://dblp.org}}")

    fields_str = ",\n".join(fields)
    return f"@{entry_type}{{{cite_key},\n{fields_str}\n}}"


def _build_entry_from_original(
    vr: VerificationResult,
    include_doi: bool,
    include_url: bool,
) -> str:
    """保留原始 BibTeX 条目（对未验证/待确认的引用使用）。"""
    ref = vr.reference
    cite_key = _resolve_cite_key(vr)

    # 如果有原始 bibtex，使用它（但替换 key 并过滤字段）
    if ref.raw_bibtex:
        bib = ref.raw_bibtex
        # 替换 cite_key（PDF 输入时需要）
        bib = _replace_cite_key(bib, cite_key)
        if not include_url:
            bib = _remove_field(bib, "url")
        return bib

    # 没有原始 bibtex，从字段重建
    fields = []
    fields.append(f"  author       = {{{_format_author_bibtex(ref.authors)}}}")
    fields.append(f"  title        = {{{{{ref.title}}}}}")
    if ref.journal:
        fields.append(f"  journal      = {{{ref.journal}}}")
    if ref.booktitle:
        fields.append(f"  booktitle    = {{{ref.booktitle}}}")
    if ref.year:
        fields.append(f"  year         = {{{ref.year}}}")
    if ref.volume:
        fields.append(f"  volume       = {{{ref.volume}}}")
    if ref.number:
        fields.append(f"  number       = {{{ref.number}}}")
    if ref.pages:
        fields.append(f"  pages        = {{{ref.pages}}}")
    if include_doi and ref.doi:
        fields.append(f"  doi          = {{{ref.doi}}}")
    if include_url and ref.url:
        fields.append(f"  url          = {{{ref.url}}}")

    fields_str = ",\n".join(fields)
    return f"@{ref.entry_type}{{{cite_key},\n{fields_str}\n}}"


def save_bibtex(report: VerificationReport, output_path: str, **kwargs):
    """保存 BibTeX 文件。"""
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    content = export_bibtex(report, **kwargs)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(content)


# ==================== DBLP 官方格式导出 ====================

def fetch_dblp_bibtex(dblp_url: str) -> Optional[str]:
    """从 DBLP 获取官方 BibTeX 条目。

    Args:
        dblp_url: DBLP 记录 URL (如 https://dblp.org/rec/conf/nips/ZhengARX18)

    Returns:
        BibTeX 字符串，或 None
    """
    import requests

    match = re.search(r"dblp\.org/rec/(.+?)(?:\.html)?$", dblp_url)
    if not match:
        return None

    key = match.group(1)
    bib_url = f"https://dblp.org/rec/{key}.bib"

    try:
        resp = requests.get(bib_url, timeout=10)
        if resp.status_code == 200:
            return resp.text.strip()
    except requests.RequestException:
        pass
    return None


def export_dblp_official(
    report: VerificationReport,
    strip_url: bool = True,
    strip_metadata: bool = True,
    strip_editor: bool = True,
) -> str:
    """导出 DBLP 官方 BibTeX（需要网络请求）。

    Args:
        report: 验证报告
        strip_url: 去除 url 字段（正式论文不需要）
        strip_metadata: 去除 timestamp/biburl/bibsource
        strip_editor: 去除 editor 字段（通常很冗长）
    """
    entries = []

    for vr in report.results:
        if vr.status != "verified" or not vr.best_match:
            continue

        cite_key = _resolve_cite_key(vr)

        # 对 DBLP 来源的结果获取官方 BibTeX
        if vr.best_match.source == "dblp" and vr.best_match.url:
            bib = fetch_dblp_bibtex(vr.best_match.url)
            if bib:
                # 替换 cite_key
                bib = _replace_cite_key(bib, cite_key)
                # 去除不需要的字段
                strip_fields = set()
                if strip_metadata:
                    strip_fields |= {"timestamp", "biburl", "bibsource"}
                if strip_url:
                    strip_fields.add("url")
                if strip_editor:
                    strip_fields.add("editor")
                if strip_fields:
                    bib = _remove_fields(bib, strip_fields)
                entries.append(bib)
                continue

        # fallback: 用缓存数据重建
        entries.append(_build_entry_from_api(
            vr, include_doi=True, include_url=False, include_dblp_fields=False,
        ))

    return "\n\n".join(entries) + "\n"


# ==================== 工具函数 ====================

def _remove_field(bib: str, field_name: str) -> str:
    """从 BibTeX 字符串中去除指定字段。"""
    return _remove_fields(bib, {field_name})


def _remove_fields(bib: str, field_names: set) -> str:
    """从 BibTeX 字符串中去除多个字段。

    处理多行字段值（如 editor 跨多行的情况）。
    """
    lines = bib.split("\n")
    filtered = []
    skipping = False

    for line in lines:
        # 检查是否是字段定义行
        field_match = re.match(r"\s*(\w+)\s*=\s*", line)
        if field_match:
            if field_match.group(1).lower() in field_names:
                skipping = True
                continue
            else:
                skipping = False

        # 跳过被删字段的后续行（多行值）
        if skipping:
            # 如果这行不是新字段定义且不是闭合大括号，继续跳过
            if not re.match(r"\s*(\w+)\s*=", line) and line.strip() != "}":
                continue
            else:
                skipping = False

        filtered.append(line)

    # 清理末尾多余逗号
    result = "\n".join(filtered)
    result = re.sub(r",(\s*\n\s*})", r"\1", result)
    return result


def _replace_cite_key(bib: str, new_key: str) -> str:
    """替换 BibTeX 条目的 cite_key。"""
    return re.sub(r"(@\w+)\{[^,]+,", rf"\1{{{new_key},", bib, count=1)
