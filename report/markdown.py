"""Markdown 报告生成器。"""

from __future__ import annotations

from pathlib import Path

from bibcheck.models import VerificationReport


_STATUS_ICONS = {
    "verified": "&#x2705;",      # 绿色对勾
    "possible_match": "&#x26A0;&#xFE0F;",  # 黄色警告
    "not_found": "&#x274C;",      # 红色叉
}

_STATUS_LABELS = {
    "verified": "已验证",
    "possible_match": "待确认",
    "not_found": "未找到",
}


def generate_markdown(report: VerificationReport) -> str:
    """生成 Markdown 格式的验证报告。"""
    lines = []
    s = report.summary

    # 状态为 verified 但字段比对有出入的条目：文献确实存在，但 bib 可能抄错了
    flagged = [r for r in report.results if r.status == "verified" and r.discrepancies]

    lines.append("# BibCheck 参考文献验证报告\n")
    lines.append(f"- **输入文件**: `{report.input_file}`")
    lines.append(f"- **验证时间**: {report.timestamp}")
    lines.append(f"- **总计**: {s['total']} 条引用\n")

    # 摘要
    lines.append("## 验证摘要\n")
    lines.append(f"| 状态 | 数量 | 占比 |")
    lines.append(f"|------|------|------|")
    lines.append(f"| {_STATUS_ICONS['verified']} 已验证 | {s['verified']} | {s['verified_pct']}% |")

    possible_pct = round(s['possible_match'] / s['total'] * 100, 1) if s['total'] else 0
    not_found_pct = round(s['not_found'] / s['total'] * 100, 1) if s['total'] else 0
    lines.append(f"| {_STATUS_ICONS['possible_match']} 待确认 | {s['possible_match']} | {possible_pct}% |")
    lines.append(f"| {_STATUS_ICONS['not_found']} 未找到 | {s['not_found']} | {not_found_pct}% |")
    if flagged:
        flagged_pct = round(len(flagged) / s['total'] * 100, 1) if s['total'] else 0
        lines.append(f"| &#x26A0;&#xFE0F; 已验证但字段存疑 | {len(flagged)} | {flagged_pct}% |")
        lines.append("")
        lines.append(
            "> 「已验证但字段存疑」指文献确实存在（匹配分已达阈值），但标题、作者或年份"
            "与数据库记录不一致，多为转引时抄错，建议逐条核对。"
        )
    lines.append("")

    # 详细结果
    lines.append("## 详细结果\n")

    # 先列出未找到的，再列待确认的，最后列已验证的
    order = {"not_found": 0, "possible_match": 1, "verified": 2}
    sorted_results = sorted(report.results, key=lambda r: order.get(r.status, 3))

    lines.append("| # | Citation Key | 标题 | 年份 | 状态 | 匹配分数 | 匹配来源 |")
    lines.append("|---|-------------|------|------|------|---------|---------|")

    for idx, vr in enumerate(sorted_results, 1):
        ref = vr.reference
        status_label = f"{_STATUS_ICONS.get(vr.status, '')} {_STATUS_LABELS.get(vr.status, vr.status)}"
        if vr.status == "verified" and vr.discrepancies:
            status_label += " &#x26A0;&#xFE0F;"
        score = f"{vr.match_score:.2f}" if vr.match_score > 0 else "-"
        source = vr.best_match.source if vr.best_match else "-"
        title_short = ref.title[:60] + "..." if len(ref.title) > 60 else ref.title

        lines.append(
            f"| {idx} | `{ref.cite_key}` | {title_short} | {ref.year or '-'} | {status_label} | {score} | {source} |"
        )

    lines.append("")

    # 已验证但字段存疑
    if flagged:
        lines.append("## 已验证但字段存疑\n")
        lines.append("文献存在，但以下字段与数据库记录不一致：\n")
        for vr in flagged:
            ref = vr.reference
            lines.append(f"### `{ref.cite_key}` (score: {vr.match_score:.2f})\n")
            lines.append(f"- **原始标题**: {ref.title}")
            if vr.best_match:
                lines.append(f"- **数据库标题**: {vr.best_match.title}")
                lines.append(f"- **匹配来源**: {vr.best_match.source}")
                if vr.best_match.url:
                    lines.append(f"- **链接**: {vr.best_match.url}")
                if vr.best_match.doi:
                    lines.append(f"- **DOI**: {vr.best_match.doi}")
            lines.append(f"- **年份**: bib={ref.year or '未知'} / 数据库={vr.best_match.year if vr.best_match else '未知'}")
            if vr.discrepancies:
                lines.append(f"- **差异**: {'; '.join(vr.discrepancies)}")
            lines.append("")

    # 未找到的详细信息
    not_found = [r for r in report.results if r.status == "not_found"]
    if not_found:
        lines.append("## 未找到的引用 (需要人工检查)\n")
        for vr in not_found:
            ref = vr.reference
            lines.append(f"### `{ref.cite_key}`\n")
            lines.append(f"- **标题**: {ref.title}")
            lines.append(f"- **作者**: {', '.join(ref.authors[:5])}")
            lines.append(f"- **年份**: {ref.year or '未知'}")
            if ref.journal:
                lines.append(f"- **期刊**: {ref.journal}")
            if ref.doi:
                lines.append(f"- **DOI**: {ref.doi}")
            lines.append("")

    # 待确认的详细信息
    possible = [r for r in report.results if r.status == "possible_match"]
    if possible:
        lines.append("## 待确认的引用\n")
        for vr in possible:
            ref = vr.reference
            lines.append(f"### `{ref.cite_key}` (score: {vr.match_score:.2f})\n")
            lines.append(f"- **原始标题**: {ref.title}")
            if vr.best_match:
                lines.append(f"- **匹配标题**: {vr.best_match.title}")
                lines.append(f"- **匹配来源**: {vr.best_match.source}")
                if vr.best_match.url:
                    lines.append(f"- **链接**: {vr.best_match.url}")
            if vr.discrepancies:
                lines.append(f"- **差异**: {'; '.join(vr.discrepancies)}")
            lines.append("")

    lines.append("---\n*Generated by BibCheck v0.1*\n")
    return "\n".join(lines)


def save_markdown(report: VerificationReport, output_path: str):
    """保存 Markdown 报告到文件。"""
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    content = generate_markdown(report)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(content)
