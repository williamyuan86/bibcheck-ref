"""BibTeX 文件解析器。"""

from __future__ import annotations

import re
from typing import List

from bibcheck.models import RawReference


# LaTeX 特殊字符映射
_LATEX_ACCENTS = {
    r"\'": "",  # acute
    r"\`": "",  # grave
    r"\^": "",  # circumflex
    r"\"": "",  # umlaut -> 直接去掉
    r"\~": "",  # tilde
    r"\=": "",  # macron
    r"\.": "",  # dot
    r"\u": "",  # breve
    r"\v": "",  # caron
    r"\H": "",  # double acute
    r"\c": "",  # cedilla
    r"\k": "",  # ogonek
    r"\b": "",  # bar under
    r"\d": "",  # dot under
    r"\r": "",  # ring
    r"\t": "",  # tie
}


def _strip_latex(text: str) -> str:
    """去除 LaTeX 格式命令，保留纯文本。"""
    if not text:
        return ""

    # 去掉双花括号 {{...}} -> ...
    text = re.sub(r"\{\{(.*?)\}\}", r"\1", text)

    # 去掉 \textit{...}, \textbf{...}, \emph{...} 等
    text = re.sub(r"\\(?:textit|textbf|emph|textrm|textsc)\{([^}]*)\}", r"\1", text)

    # 处理 LaTeX 重音: {\"o} -> o, {\i} -> i
    text = re.sub(r"\{\\['\"`^~=.uvHckbdrt]\s*\{?(\w)\}?\}", r"\1", text)
    text = re.sub(r"\\['\"`^~=.uvHckbdrt]\s*\{?(\w)\}?", r"\1", text)

    # {\i} -> i (无点i)
    text = text.replace(r"{\i}", "i")
    text = text.replace(r"\i ", "i")

    # 去掉剩余单花括号
    text = text.replace("{", "").replace("}", "")

    # 去掉 LaTeX 反斜杠命令残留
    text = re.sub(r"\\[a-zA-Z]+\s*", "", text)

    # 压缩空白
    text = re.sub(r"\s+", " ", text).strip()

    return text


def _parse_authors(author_str: str) -> List[str]:
    """解析 BibTeX 作者字段，返回作者列表。"""
    if not author_str:
        return []

    # 按 " and " 分割
    parts = re.split(r"\s+and\s+", author_str)
    authors = []
    for part in parts:
        name = _strip_latex(part.strip())
        if name and name.lower() != "others":
            authors.append(name)
    return authors


def _parse_year(year_str: str) -> int | None:
    """提取年份数字。"""
    if not year_str:
        return None
    match = re.search(r"(\d{4})", str(year_str))
    return int(match.group(1)) if match else None


def parse_bibtex_file(file_path: str) -> List[RawReference]:
    """解析 BibTeX 文件，返回 RawReference 列表。

    使用自定义解析器而非 bibtexparser，以更好地处理各种 LaTeX 转义。
    """
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    return parse_bibtex_string(content)


def parse_bibtex_string(content: str) -> List[RawReference]:
    """解析 BibTeX 字符串内容。"""
    entries = []

    # 匹配 @type{key, ... }  — 使用花括号平衡来正确匹配
    # 先找到所有 @type{key 的起始位置
    entry_starts = list(re.finditer(r"@(\w+)\s*\{", content))

    for idx, match in enumerate(entry_starts):
        entry_type = match.group(1).lower()
        if entry_type in ("comment", "string", "preamble"):
            continue

        start = match.end()

        # 找到平衡的右花括号
        depth = 1
        pos = start
        while pos < len(content) and depth > 0:
            if content[pos] == "{":
                depth += 1
            elif content[pos] == "}":
                depth -= 1
            pos += 1

        entry_body = content[start:pos - 1]
        raw_bibtex = content[match.start():pos]

        # 提取 cite_key
        key_match = re.match(r"\s*([^,\s]+)\s*,", entry_body)
        if not key_match:
            continue
        cite_key = key_match.group(1).strip()
        fields_str = entry_body[key_match.end():]

        # 解析字段
        fields = _parse_fields(fields_str)

        ref = RawReference(
            cite_key=cite_key,
            entry_type=entry_type,
            title=_strip_latex(fields.get("title", "")),
            authors=_parse_authors(fields.get("author", "")),
            year=_parse_year(fields.get("year", "")),
            doi=fields.get("doi", "").strip() or None,
            journal=_strip_latex(fields.get("journal", "")),
            booktitle=_strip_latex(fields.get("booktitle", "")),
            volume=fields.get("volume", "").strip() or None,
            number=fields.get("number", "").strip() or None,
            pages=fields.get("pages", "").strip() or None,
            url=fields.get("url", "").strip() or None,
            raw_bibtex=raw_bibtex,
        )
        entries.append(ref)

    return entries


def _parse_fields(text: str) -> dict:
    """解析 BibTeX 条目的字段。"""
    fields = {}
    # 状态机解析 key = {value} 或 key = "value" 或 key = number
    pos = 0
    while pos < len(text):
        # 跳过空白和逗号
        while pos < len(text) and text[pos] in " \t\n\r,":
            pos += 1
        if pos >= len(text):
            break

        # 读取字段名
        key_match = re.match(r"(\w+)\s*=\s*", text[pos:])
        if not key_match:
            pos += 1
            continue

        key = key_match.group(1).lower()
        pos += key_match.end()

        if pos >= len(text):
            break

        # 读取字段值
        if text[pos] == "{":
            # 花括号界定值
            depth = 1
            start = pos + 1
            pos += 1
            while pos < len(text) and depth > 0:
                if text[pos] == "{":
                    depth += 1
                elif text[pos] == "}":
                    depth -= 1
                pos += 1
            value = text[start:pos - 1]
        elif text[pos] == '"':
            # 双引号界定值
            start = pos + 1
            pos += 1
            while pos < len(text) and text[pos] != '"':
                pos += 1
            value = text[start:pos]
            pos += 1
        else:
            # 裸值（数字等）
            val_match = re.match(r"(\S+)", text[pos:])
            if val_match:
                value = val_match.group(1).rstrip(",")
                pos += len(val_match.group(1))
            else:
                pos += 1
                continue

        fields[key] = value

    return fields
