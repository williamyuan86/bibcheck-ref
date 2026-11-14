#!/usr/bin/env python3
"""参考文献校准：在 bibcheck 的存在性验证之上，补一层元数据正确性审计。

为什么需要这层：
    bibcheck 的判定是 match_score = 0.7*标题 + 0.2*作者 + 0.1*年份，且
    "DOI 完全相同 -> 直接 1.0 且 discrepancies 为空"。于是两类错误会被漏掉：
      1. DOI/标题对得上，但作者或年份写错 -> 仍判 verified，discrepancies 为空；
      2. 标题被改写（例如漏掉副标题），相似度刚好卡在阈值上 -> 判 verified。
    另外作者相似度用的是 Jaccard，而 bib 通常只列前 10 位、数据库返回 50~100 位，
    分母被放大导致同一批人也被算成 0.2。这里改用"覆盖率"（bib 的姓氏有多少
    出现在数据库作者列表里），避免这类误报。

用法：
    python audit.py refs.bib
    python audit.py refs.bib --apis openalex,crossref,dblp --output-dir out/
    python audit.py paper.pdf --format json

退出码：
    0 = 无可疑条目
    1 = 存在 P0（未找到）或 P1（元数据不符）
    2 = 运行失败
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------- 依赖检查


def _require_bibcheck():
    try:
        from bibcheck.config import BibCheckConfig  # noqa: F401
        from bibcheck.verifier import BibVerifier  # noqa: F401
    except ImportError:
        sys.stderr.write(
            "[FATAL] 缺少 bibcheck-ref。安装：\n"
            "  pip install bibcheck-ref\n"
            "或指定解释器：python -m pip install bibcheck-ref\n"
        )
        raise SystemExit(2)


# ---------------------------------------------------------------- 文本工具


def norm(text: str) -> str:
    """标题/姓名标准化：去 LaTeX、去变音符号、去标点、压空白。"""
    if not text:
        return ""
    t = text.lower()
    t = re.sub(r"\\[a-zA-Z]+\s*", "", t)
    t = t.replace("{", "").replace("}", "")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def similarity(a: str, b: str) -> float:
    """标题相似度：SequenceMatcher 与 token Jaccard 的加权，0~1。"""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    jac = len(ta & tb) / len(ta | tb) if (ta and tb) else 0.0
    return 0.7 * seq + 0.3 * jac


def last_name(author: str) -> str:
    """从 "Last, First" 或 "First Last" 中取姓氏。"""
    if not author or not author.strip():
        return ""
    a = author.strip()
    if "," in a:
        return norm(a.split(",")[0])
    parts = a.split()
    return norm(parts[-1]) if parts else ""


# 姓氏前缀：荷兰/德语姓名里 "van Elteren" 与 "Elteren" 是同一人，
# 数据库和 bib 常常一边带前缀一边不带，必须容忍，否则全是误报。
NAME_PREFIXES = {"van", "von", "de", "der", "den", "del", "della", "di", "da", "du", "la", "le", "ter", "ten", "st"}

# 团体署名：作者字段写 "Qwen Team" / "Open X-Embodiment Collaboration" 时，
# 数据库给的是完整个人名单，覆盖率天然为 0，不能据此判错。
TEAM_PATTERN = re.compile(r"\b(team|group|collaboration|contributors|consortium)\b", re.IGNORECASE)


def is_team_author(authors: List[str]) -> bool:
    """判断 bib 的作者字段是否是团体署名而非个人名单。"""
    if not authors:
        return False
    if len(authors) == 1 and TEAM_PATTERN.search(authors[0]):
        return True
    # 像 "Open X-Embodiment Collaboration" 这种混在列表里的
    return all(TEAM_PATTERN.search(a) for a in authors if a)


def name_in_set(target: str, pool: set) -> bool:
    """判断姓氏是否出现在集合中，容忍 "van elteren" vs "elteren" 这类前缀差异。"""
    if not target:
        return True
    if target in pool:
        return True
    target_tokens = target.split()
    core = " ".join(t for t in target_tokens if t not in NAME_PREFIXES) or target
    if core in pool:
        return True
    for cand in pool:
        if not cand:
            continue
        cand_core = " ".join(t for t in cand.split() if t not in NAME_PREFIXES) or cand
        if core == cand_core:
            return True
    return False


def author_coverage(bib_authors: List[str], api_authors: List[str]) -> Tuple[float, List[str]]:
    """bib 作者被数据库覆盖的比例。

    用覆盖率而不是 Jaccard，因为 bib 常只列前 10 位而数据库返回完整名单，
    Jaccard 的分母会被放大，同一批人也会被判为低重合。
    """
    bib = [last_name(a) for a in bib_authors]
    bib = [x for x in bib if x]
    api = {last_name(a) for a in api_authors}
    api.discard("")
    if not bib:
        return 1.0, []
    missing = [x for x in bib if not name_in_set(x, api)]
    return (len(bib) - len(missing)) / len(bib), missing


def year_gap(bib_year: Optional[int], api_year: Optional[int]) -> Optional[int]:
    if bib_year is None or api_year is None:
        return None
    return abs(int(bib_year) - int(api_year))


# ---------------------------------------------------------------- 数据结构

P0 = "P0_NOT_FOUND"       # 数据库查不到，疑似幽灵引用
P1 = "P1_METADATA_WRONG"  # 查得到，但字段对不上
P2 = "P2_NEEDS_REVIEW"    # 信息不全或温和不符，需人工确认
OK = "OK"


@dataclass
class Finding:
    cite_key: str
    level: str
    title: str
    year: Optional[int]
    status: str
    score: float
    problems: List[str] = field(default_factory=list)
    bib_values: Dict[str, Any] = field(default_factory=dict)
    api_values: Dict[str, Any] = field(default_factory=dict)
    source: str = ""
    url: str = ""
    doi: str = ""


def classify(ref, result, title_thr: float = 0.85, author_thr: float = 0.80) -> Finding:
    """把 bibcheck 的单条结果转成分级结论 + 字段级问题清单。"""
    f = Finding(
        cite_key=ref.cite_key,
        level=OK,
        title=ref.title,
        year=ref.year,
        status=result.status,
        score=result.match_score,
        source=getattr(result.best_match, "source", "") if result.best_match else "",
    )
    f.bib_values = {
        "title": ref.title,
        "authors": ref.authors,
        "year": ref.year,
        "venue": ref.journal or ref.booktitle or "",
        "doi": ref.doi or "",
    }

    if result.status == "not_found" or not result.best_match:
        f.level = P0
        f.problems.append("在所选数据库中未检索到匹配记录，需人工确认是否为幽灵引用")
        return f

    m = result.best_match
    f.api_values = {
        "title": m.title,
        "authors": m.authors,
        "year": m.year,
        "venue": m.venue or "",
        "doi": m.doi or "",
    }
    f.url = m.url or ""
    f.doi = m.doi or ""

    t_sim = similarity(ref.title, m.title)
    cov, missing = author_coverage(ref.authors, m.authors)
    gap = year_gap(ref.year, m.year)
    team = is_team_author(ref.authors)

    problems: List[str] = []
    severe = False

    # 作者和年份都对得上时，标题差异只可能是笔误——这是最可靠的"抄错标题"信号
    corroborated = (cov >= author_thr) and (gap is None or gap <= 1)

    # 标题：低于阈值视为被改写（漏副标题、换了措辞、记错）
    if t_sim < title_thr:
        problems.append(f"标题相似度仅 {t_sim:.2f}，原文可能被改写或记错")
        if t_sim < 0.6 or corroborated:
            severe = True

    # 作者：覆盖率低于阈值说明 bib 里的作者在数据库名单中找不到
    if cov < author_thr:
        if team:
            # 团体署名 vs 个人名单，无法逐一对齐，属正常差异
            problems.append(
                f"bib 为团体署名（{ref.authors[0][:40]}），数据库列出 {len(m.authors)} 位个人作者，无法逐一对齐"
            )
        else:
            problems.append(
                f"作者覆盖率 {cov:.2f}，bib 中 {len(missing)} 位姓氏未出现在数据库名单：{', '.join(missing[:5])}"
            )
            if cov < 0.5:
                severe = True

    # 年份：允许 ±1（预印本 vs 正式发表）；bib 更新 3 年内视为版本差异，不判错
    if gap is not None and gap > 1:
        if ref.year and m.year and ref.year > m.year and gap <= 3:
            problems.append(
                f"bib 年份比数据库新 {gap} 年（bib={ref.year} / 数据库={m.year}），"
                f"多为「预印本 → 正式发表」之差，需确认引用的是哪一版"
            )
        else:
            problems.append(f"年份差 {gap} 年：bib={ref.year} 数据库={m.year}")
            severe = True

    if result.status == "verified":
        # 被判 verified 却仍有字段问题 -> 正是 bibcheck 的盲区
        f.level = P1 if (problems and severe) else (P2 if problems else OK)
    else:  # possible_match
        if not problems:
            # 逐项核对全部通过，只是 bibcheck 综合分没到阈值：是它的打分算法吃亏，不是文献有问题
            gap_txt = "未知" if gap is None else str(gap)
            problems.append(
                f"逐项核对均通过（标题 {t_sim:.2f}、作者覆盖 {cov:.2f}、年份差 {gap_txt}），"
                f"但 bibcheck 综合分 {result.match_score:.2f} 未达 0.80。"
                f"其作者相似度用 Jaccard，对「bib 只列前几位 / 数据库返回上百人」的长名单天然吃亏，多属算法偏差"
            )
            f.level = P2
        else:
            f.level = P1 if severe else P2

    f.problems = problems
    return f


def pdf_extraction_quality(findings: List[Finding]) -> Tuple[int, List[str]]:
    """粗检 PDF 抽取质量。

    bibcheck 的 PDF 解析按行抓取，双栏排版下会把页码、正文行、[n] 引用标记
    混进标题里。这类 title 交给检索源必然查不到，若直接报告会给出一堆假的
    「幽灵引用」。这里先量化噪声比例，再决定要不要提醒用户换 .bib。
    """
    noisy: List[str] = []
    for f in findings:
        t = f.bib_values.get("title", "") or ""
        if (
            re.search(r"\[\d+\]", t)                 # [10] 这类引用序号
            or re.search(r"\b\d{3}\s*\n\s*\d{3}\b", t)  # 769 / 712 这种双栏页码
            or "\n" in t                              # 跨行拼接
            or len(t) > 200                           # 明显把多行正文吞进来了
        ):
            noisy.append(f.cite_key)
    return len(noisy), noisy


# ---------------------------------------------------------------- 自动修复

# 允许自动修正的级别。P0 没有可信来源（数据库里根本没这条），永远不碰。
FIXABLE_LEVELS = (P1, P2)

# 标题相似度高于此值就不动：剩下的差异通常是大小写、连字符、标点，
# 强行覆盖反而可能把作者自己调过的排版改坏。
TITLE_FIX_THRESHOLD = 0.95

# 默认修的字段。作者名单默认不在其中：数据库返回的是完整名单
# （RT-2 54 位、DROID 98 位），直接塞进 bib 会把条目撑爆，
# 而且姓名格式（"Last, First" vs "First Last"）转换容易出错。
DEFAULT_FIX_FIELDS = ("title", "year")


def _escape_latex(text: str) -> str:
    """转义会破坏 LaTeX 编译的字符，已经是 \\& 这种形式的不重复转义。"""
    return re.sub(r"(?<!\\)([&%#_])", r"\\\1", text)


def _find_field_span(raw: str, field: str):
    """在 bib entry 原文里定位字段值的跨度，返回 (start, end) 或 None。

    花括号按深度配对，避免把 `{CNN}` 这类嵌套截断成半个值。
    """
    m = re.search(
        r"(?<![A-Za-z0-9_])" + re.escape(field) + r"\s*=\s*", raw, re.IGNORECASE
    )
    if not m:
        return None

    i = m.end()
    if i >= len(raw):
        return None

    if raw[i] == "{":
        depth = 0
        for j in range(i, len(raw)):
            if raw[j] == "{":
                depth += 1
            elif raw[j] == "}":
                depth -= 1
                if depth == 0:
                    return (i + 1, j)
        return None

    if raw[i] == '"':
        j = raw.find('"', i + 1)
        return (i + 1, j) if j > 0 else None

    m2 = re.match(r"[^,}\n]+", raw[i:])
    return (i, i + len(m2.group(0))) if m2 else None


def _insert_field(raw: str, field: str, value: str) -> str:
    """字段原本不存在时，插到 entry 末尾（保持 bib 合法）。"""
    idx = raw.rfind("}")
    if idx < 0:
        return raw
    head = raw[:idx].rstrip()
    if not head.endswith(","):
        head += ","
    return f"{head}\n  {field} = {{{value}}},\n}}"


def replace_field(raw: str, field: str, value: str) -> str:
    """只替换目标字段的值，其余内容（注释、缩进、字段顺序）原样保留。"""
    span = _find_field_span(raw, field)
    if span is None:
        return _insert_field(raw, field, value)
    start, end = span
    return raw[:start] + value + raw[end:]


def plan_entry_fix(finding: Finding, fields) -> List[Tuple[str, object, object, str]]:
    """为单条 finding 生成字段级修改计划。

    返回 [(field, 旧值, 新值, 依据)]，空列表表示这条不需要/不适合自动修。
    """
    plan: List[Tuple[str, object, object, str]] = []
    # P0 没有可信来源；其余级别的条目只要数据库给了信息就可以参与修复。
    if finding.level == P0 or not finding.api_values:
        return plan

    bib, api = finding.bib_values, finding.api_values

    if "title" in fields and finding.level in FIXABLE_LEVELS:
        old_title = bib.get("title") or ""
        new_title = api.get("title") or ""
        if old_title and new_title:
            sim = similarity(old_title, new_title)
            if sim < TITLE_FIX_THRESHOLD:
                plan.append(("title", old_title, new_title, f"标题相似度 {sim:.2f}，按数据库更正"))

    if "year" in fields and finding.level in FIXABLE_LEVELS:
        old_year, new_year = bib.get("year"), api.get("year")
        if old_year and new_year and abs(int(old_year) - int(new_year)) > 1:
            # bib 更新且差 ≤3 年 → 预印本，用户可能刻意引用正式发表年，不修
            if not (int(old_year) > int(new_year) and int(old_year) - int(new_year) <= 3):
                plan.append(("year", old_year, new_year, "bib 年份比数据库旧，按数据库更正"))

    if "doi" in fields:
        old_doi = (bib.get("doi") or "").strip()
        new_doi = (api.get("doi") or "").strip()
        if not old_doi and new_doi:
            plan.append(("doi", "", new_doi, "bib 缺 DOI，从数据库补全"))

    return plan


def apply_fixes(
    bib_path: str,
    findings: List[Finding],
    fields,
    out_path: str,
) -> List[Tuple[str, List[Tuple[str, object, object, str]]]]:
    """按修复计划重写 bib，返回实际应用的变更列表。

    用原文片段替换而不是重新序列化整个库：bib 里的注释、字段顺序、
    手工对齐的缩进都能保留下来，diff 也干净。
    """
    from bibcheck.parsers.bibtex_parser import parse_bibtex_file

    refs = {r.cite_key: r for r in parse_bibtex_file(bib_path)}
    with open(bib_path, encoding="utf-8") as fh:
        content = fh.read()

    applied: List[Tuple[str, List[Tuple[str, object, object, str]]]] = []

    for finding in findings:
        if finding.level not in FIXABLE_LEVELS:
            continue
        ref = refs.get(finding.cite_key)
        if ref is None or not ref.raw_bibtex:
            continue

        plan = plan_entry_fix(finding, fields)
        if not plan:
            continue

        new_raw = ref.raw_bibtex
        for field, _old, new, _reason in plan:
            value = _escape_latex(str(new)) if field == "title" else str(new)
            new_raw = replace_field(new_raw, field, value)

        if new_raw != ref.raw_bibtex and ref.raw_bibtex in content:
            content = content.replace(ref.raw_bibtex, new_raw, 1)
            applied.append((finding.cite_key, plan))

    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(content)

    return applied


def render_fix_markdown(
    applied: List[Tuple[str, List[Tuple[str, object, object, str]]]],
    out_path: str,
    fields,
) -> str:
    lines = [
        "# 参考文献自动修复清单",
        "",
        f"- **输出文件**：`{out_path}`",
        f"- **修复字段**：{', '.join(fields)}",
        f"- **条目数**：{len(applied)}",
        "",
    ]
    if not applied:
        lines.append("没有可自动修复的条目。")
        return "\n".join(lines)

    lines.append("| Citation Key | 字段 | 原值 | 更正为 | 依据 |")
    lines.append("|---|---|---|---|---|")
    for key, plan in applied:
        for field, old, new, reason in plan:
            old_s = str(old).replace("|", "\\|")[:60]
            new_s = str(new).replace("|", "\\|")[:60]
            lines.append(f"| `{key}` | {field} | {old_s} | {new_s} | {reason} |")

    lines.append("")
    lines.append("> 作者名单、会议/期刊名不在默认修复范围内：数据库返回的是完整作者名单，")
    lines.append("> 直接写入会撑爆条目，且姓名格式转换易出错。这些请人工核对。")
    return "\n".join(lines)


# ---------------------------------------------------------------- 报告生成


LEVEL_ORDER = {P0: 0, P1: 1, P2: 2, OK: 3}
LEVEL_LABEL = {
    P0: "🔴 未找到（疑似幽灵引用）",
    P1: "🟠 元数据不符（需修正）",
    P2: "🟡 待人工确认",
    OK: "✅ 通过",
}


def render_markdown(report, findings: List[Finding], input_file: str, apis: str) -> str:
    counts = {lvl: sum(1 for f in findings if f.level == lvl) for lvl in (P0, P1, P2, OK)}
    total = len(findings)
    suspicious = counts[P0] + counts[P1]

    lines = [
        "# 参考文献校准报告",
        "",
        f"- **输入文件**：`{input_file}`",
        f"- **检索源**：{apis}",
        f"- **条目总数**：{total}",
        f"- **判定**：{'❌ 发现 ' + str(suspicious) + ' 条必须处理的问题' if suspicious else '✅ 未发现必须处理的问题'}",
        "",
        "## 摘要",
        "",
        "| 级别 | 数量 | 含义 |",
        "|---|---|---|",
        f"| 🔴 未找到 | {counts[P0]} | 数据库中查不到，疑似幽灵引用 |",
        f"| 🟠 元数据不符 | {counts[P1]} | 存在该文献，但标题/作者/年份有错 |",
        f"| 🟡 待确认 | {counts[P2]} | 信息不全或轻微不符，需人工判断 |",
        f"| ✅ 通过 | {counts[OK]} | 字段一致 |",
        "",
    ]

    def section(level: str) -> None:
        items = [f for f in findings if f.level == level]
        if not items:
            return
        lines.append(f"## {LEVEL_LABEL[level]}")
        lines.append("")
        for f in items:
            lines.append(f"### `{f.cite_key}`")
            lines.append("")
            lines.append(f"- **bib 标题**：{f.bib_values.get('title', '')}")
            if f.level != P0:
                lines.append(f"- **数据库标题**：{f.api_values.get('title', '')}")
            lines.append(
                f"- **bib 年份**：{f.bib_values.get('year')}　**数据库年份**：{f.api_values.get('year', '—')}"
            )
            if f.level != P0:
                lines.append(f"- **匹配来源**：{f.source}　**匹配分**：{f.score:.2f}")
                if f.doi:
                    lines.append(f"- **DOI**：{f.doi}")
                if f.url:
                    lines.append(f"- **链接**：{f.url}")
            for p in f.problems:
                lines.append(f"- **问题**：{p}")
            lines.append("")

    for lvl in (P0, P1, P2):
        section(lvl)

    if counts[OK]:
        lines.append(f"## ✅ 通过（{counts[OK]} 条）")
        lines.append("")
        lines.append("字段与数据库一致，无需处理。")
        lines.append("")
        lines.append("<details><summary>展开列表</summary>")
        lines.append("")
        for f in findings:
            if f.level == OK:
                lines.append(f"- `{f.cite_key}` {f.title[:70]}")
        lines.append("")
        lines.append("</details>")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------- 主流程


def main() -> int:
    ap = argparse.ArgumentParser(
        description="参考文献校准：存在性验证 + 元数据正确性审计",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python audit.py refs.bib\n"
            "  python audit.py paper.pdf --apis openalex,crossref,dblp\n"
            "  python audit.py refs.bib --format json --output-dir out/\n"
        ),
    )
    ap.add_argument("input_file", help="输入 .bib 或 .pdf")
    ap.add_argument("--apis", default="openalex,crossref",
                    help="检索源，逗号分隔（默认 openalex,crossref；可选 dblp,semanticscholar,arxiv,serpapi）")
    ap.add_argument("--output-dir", default="reference-audit-output", help="输出目录")
    ap.add_argument("--format", choices=["md", "json", "both"], default="both", help="报告格式")
    ap.add_argument("--no-cache", action="store_true", help="禁用缓存，强制重新查询")
    ap.add_argument("--concurrency", type=int, default=3, help="并发数（默认 3）")
    ap.add_argument("--title-threshold", type=float, default=0.85, help="标题相似度阈值")
    ap.add_argument("--author-threshold", type=float, default=0.80, help="作者覆盖率阈值")
    ap.add_argument("--openalex-mailto", default=os.environ.get("OPENALEX_MAILTO"),
                    help="OpenAlex polite pool 邮箱（可走 OPENALEX_MAILTO 环境变量）")
    ap.add_argument("--quiet", action="store_true", help="不打印进度")
    ap.add_argument(
        "--fix", action="store_true",
        help="按数据库记录生成修正后的 bib（默认只改标题与明确过时的年份）",
    )
    ap.add_argument(
        "--fix-fields", default=",".join(DEFAULT_FIX_FIELDS),
        help=f"要修复的字段，逗号分隔（默认 {','.join(DEFAULT_FIX_FIELDS)}；可选 doi）",
    )
    ap.add_argument(
        "--in-place", action="store_true",
        help="直接覆盖原 bib（会先备份为 .bak）。默认写到 <name>.fixed.bib",
    )
    args = ap.parse_args()

    if not os.path.exists(args.input_file):
        sys.stderr.write(f"[FATAL] 文件不存在：{args.input_file}\n")
        return 2

    _require_bibcheck()
    from bibcheck.config import BibCheckConfig
    from bibcheck.verifier import BibVerifier

    api_list = [a.strip() for a in args.apis.split(",") if a.strip()]
    cfg = BibCheckConfig(
        apis=api_list,
        concurrency=args.concurrency,
        cache_enabled=not args.no_cache,
        openalex_mailto=args.openalex_mailto,
    )

    if not args.quiet:
        sys.stderr.write(f"正在校验 {args.input_file}（源：{','.join(api_list)}）...\n")

    verifier = BibVerifier(cfg)
    try:
        report = verifier.verify_file(args.input_file)
    finally:
        try:
            verifier.close()
        except Exception:
            pass

    findings = [
        classify(r.reference, r, args.title_threshold, args.author_threshold)
        for r in report.results
    ]
    findings.sort(key=lambda f: (LEVEL_ORDER[f.level], -f.score))

    # PDF 抽取质量告警：噪声过三成说明解析本身就失败了，此时的「未找到」不可信
    if args.input_file.lower().endswith(".pdf"):
        noisy_n, noisy_keys = pdf_extraction_quality(findings)
        if findings and noisy_n / len(findings) >= 0.3:
            sys.stderr.write(
                f"\n[WARN] PDF 抽取质量差：{noisy_n}/{len(findings)} 条标题含页码、引用序号或跨行噪声。\n"
                f"       bibcheck 的 PDF 解析按行抓取，双栏排版下不可靠，上面的「未找到」多为解析失败，\n"
                f"       不是真的幽灵引用。建议改用论文的 .bib 文件；确需从 PDF 走，先 pdftotext -layout\n"
                f"       抽出参考文献段再校验。噪声示例：{', '.join(noisy_keys[:3])}\n\n"
            )

    os.makedirs(args.output_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(args.input_file))[0]

    if args.format in ("md", "both"):
        md_path = os.path.join(args.output_dir, f"{stem}.audit.md")
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(render_markdown(report, findings, args.input_file, ",".join(api_list)))
        print(f"Markdown 报告: {md_path}")

    counts = {lvl: sum(1 for f in findings if f.level == lvl) for lvl in (P0, P1, P2, OK)}

    if args.format in ("json", "both"):
        json_path = os.path.join(args.output_dir, f"{stem}.audit.json")
        payload = {
            "input_file": args.input_file,
            "apis": api_list,
            "total": len(findings),
            "summary": {
                "P0_not_found": counts[P0],
                "P1_metadata_wrong": counts[P1],
                "P2_needs_review": counts[P2],
                "ok": counts[OK],
            },
            "findings": [
                {
                    "cite_key": f.cite_key,
                    "level": f.level,
                    "status": f.status,
                    "score": round(f.score, 4),
                    "problems": f.problems,
                    "bib": f.bib_values,
                    "api": f.api_values,
                    "source": f.source,
                    "url": f.url,
                    "doi": f.doi,
                }
                for f in findings
            ],
        }
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        print(f"JSON  报告: {json_path}")

    if args.fix:
        fields = tuple(f.strip() for f in args.fix_fields.split(",") if f.strip())
        if args.in_place:
            backup = args.input_file + ".bak"
            shutil.copy2(args.input_file, backup)
            out_bib = args.input_file
            print(f"\n已备份原文件: {backup}")
        else:
            out_bib = os.path.join(args.output_dir, f"{stem}.fixed.bib")

        applied = apply_fixes(args.input_file, findings, fields, out_bib)
        fix_md_path = os.path.join(args.output_dir, f"{stem}.fix.md")
        with open(fix_md_path, "w", encoding="utf-8") as fh:
            fh.write(render_fix_markdown(applied, out_bib, fields))

        print(f"修正后 bib: {out_bib}")
        print(f"修复清单  : {fix_md_path}")
        print(f"自动修复  : {len(applied)} 条（字段：{', '.join(fields)}）")
        if not applied:
            print("           没有可自动修复的条目；P0 与作者名单仍需人工处理")

    print(
        f"\n总计 {len(findings)} | 未找到 {counts[P0]} | 元数据不符 {counts[P1]} | "
        f"待确认 {counts[P2]} | 通过 {counts[OK]}"
    )
    return 1 if (counts[P0] or counts[P1]) else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        sys.stderr.write("\n已中断\n")
        raise SystemExit(2)
