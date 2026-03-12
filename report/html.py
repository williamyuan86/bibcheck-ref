"""HTML 报告生成器。"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from bibcheck.models import VerificationReport


def generate_html(report: VerificationReport) -> str:
    """生成 HTML 格式的验证报告。"""
    template_dir = Path(__file__).parent / "templates"
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html"]),
    )
    template = env.get_template("report.html")

    # 排序：未找到 > 待确认 > 已验证
    order = {"not_found": 0, "possible_match": 1, "verified": 2}
    sorted_results = sorted(report.results, key=lambda r: order.get(r.status, 3))

    return template.render(
        report=report,
        summary=report.summary,
        results=sorted_results,
    )


def save_html(report: VerificationReport, output_path: str):
    """保存 HTML 报告到文件。"""
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    content = generate_html(report)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(content)
