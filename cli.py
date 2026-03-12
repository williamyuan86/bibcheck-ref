"""BibCheck 命令行界面。"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(
        prog="bibcheck",
        description="BibCheck: 参考文献存在性验证工具",
    )
    subparsers = parser.add_subparsers(dest="command", help="子命令")

    # verify 子命令
    verify_parser = subparsers.add_parser("verify", help="验证参考文献文件")
    verify_parser.add_argument("input_file", help="输入文件路径 (.bib 或 .pdf)")
    verify_parser.add_argument(
        "--format", choices=["md", "html", "both"], default="both",
        help="报告格式 (默认: both)",
    )
    verify_parser.add_argument(
        "--output-dir", default="output/bibcheck",
        help="输出目录 (默认: output/bibcheck)",
    )
    verify_parser.add_argument(
        "--apis", default="openalex,crossref,semanticscholar",
        help="使用的 API，逗号分隔。可选: openalex, crossref, dblp, semanticscholar, arxiv, opencitations, serpapi (默认: openalex,crossref,semanticscholar)",
    )
    verify_parser.add_argument(
        "--serpapi-key", default=None,
        help="SerpAPI key (也可通过 SERPAPI_KEY 环境变量设置)",
    )
    verify_parser.add_argument("--no-cache", action="store_true", help="禁用缓存")
    verify_parser.add_argument(
        "--concurrency", type=int, default=3,
        help="并发请求数 (默认: 3)",
    )
    verify_parser.add_argument(
        "--export-bib", action="store_true",
        help="导出已验证引用为干净的 .bib 文件",
    )
    verify_parser.add_argument(
        "--export-mode", choices=["verified", "verified_and_possible", "all"],
        default="verified",
        help="导出范围 (默认: verified — 只导出已验证的)",
    )
    verify_parser.add_argument(
        "--export-dblp", action="store_true",
        help="使用 DBLP 官方 BibTeX 格式导出（需要联网，但格式最规范）",
    )
    verify_parser.add_argument(
        "--no-doi", action="store_true",
        help="导出 bib 时不包含 DOI 字段",
    )
    verify_parser.add_argument(
        "--openalex-mailto", default=None,
        help="OpenAlex polite pool 邮箱 (100 req/s)。也可通过 OPENALEX_MAILTO 环境变量设置",
    )
    verify_parser.add_argument("--config", default=None, help="YAML 配置文件路径")
    verify_parser.add_argument("--verbose", "-v", action="store_true", help="详细输出")

    # web 子命令
    web_parser = subparsers.add_parser("web", help="启动 Web 界面")
    web_parser.add_argument("--port", type=int, default=8765, help="端口号 (默认: 8765)")
    web_parser.add_argument("--host", default="0.0.0.0", help="绑定地址 (默认: 0.0.0.0)")

    args = parser.parse_args()

    if args.command == "verify":
        _run_verify(args)
    elif args.command == "web":
        _run_web(args)
    else:
        parser.print_help()
        sys.exit(1)


def _run_verify(args):
    """执行验证命令。"""
    from bibcheck.config import BibCheckConfig
    from bibcheck.verifier import BibVerifier
    from bibcheck.report.markdown import save_markdown
    from bibcheck.report.html import save_html

    # 检查输入文件
    if not os.path.exists(args.input_file):
        print(f"错误: 文件不存在: {args.input_file}", file=sys.stderr)
        sys.exit(1)

    # 加载配置
    config = BibCheckConfig.load(args.config)
    config.apis = [a.strip() for a in args.apis.split(",")]
    config.output_dir = args.output_dir
    config.output_format = args.format
    config.concurrency = args.concurrency

    if args.serpapi_key:
        config.serpapi_key = args.serpapi_key
        if "serpapi" not in config.apis:
            config.apis.append("serpapi")

    if args.openalex_mailto:
        config.openalex_mailto = args.openalex_mailto

    if args.no_cache:
        config.cache_enabled = False

    # 创建验证器
    verifier = BibVerifier(config)

    # 进度回调
    try:
        from tqdm import tqdm
        pbar = None

        def progress(current, total, cite_key):
            nonlocal pbar
            if pbar is None and total > 0:
                pbar = tqdm(total=total, desc="验证中", unit="ref")
            if pbar and current <= total:
                pbar.set_postfix_str(cite_key[:30] if cite_key != "done" else "完成")
                pbar.update(1) if current < total else None
                if cite_key == "done" and pbar:
                    pbar.close()
    except ImportError:
        def progress(current, total, cite_key):
            if cite_key == "done":
                print(f"\n验证完成: {total} 条引用")
            elif args.verbose:
                print(f"  [{current + 1}/{total}] {cite_key}")
            elif current == 0:
                print(f"正在验证 {total} 条引用...")

    # 执行验证
    print(f"BibCheck: 正在解析 {args.input_file} ...")
    report = verifier.verify_file(args.input_file, progress_callback=progress)
    verifier.close()

    # 输出摘要
    s = report.summary
    print(f"\n验证结果:")
    print(f"  总计:   {s['total']} 条")
    print(f"  已验证: {s['verified']} 条 ({s['verified_pct']}%)")
    print(f"  待确认: {s['possible_match']} 条")
    print(f"  未找到: {s['not_found']} 条")

    # 生成报告
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.format in ("md", "both"):
        md_path = output_dir / "report.md"
        save_markdown(report, str(md_path))
        print(f"\nMarkdown 报告: {md_path}")

    if args.format in ("html", "both"):
        html_path = output_dir / "report.html"
        save_html(report, str(html_path))
        print(f"HTML 报告:     {html_path}")

    # 导出 BibTeX
    if args.export_bib or args.export_dblp:
        export_count = sum(
            1 for r in report.results
            if (args.export_mode == "verified" and r.status == "verified")
            or (args.export_mode == "verified_and_possible" and r.status != "not_found")
            or (args.export_mode == "all")
        )

        if args.export_dblp:
            # DBLP 官方格式（联网获取，格式最规范）
            from bibcheck.exporter import export_dblp_official
            bib_path = output_dir / "verified_dblp.bib"
            content = export_dblp_official(report, strip_url=True, strip_metadata=True, strip_editor=True)
            bib_path.parent.mkdir(parents=True, exist_ok=True)
            bib_path.write_text(content, encoding="utf-8")
            print(f"BibTeX (DBLP): {bib_path} ({export_count} 条)")
        else:
            # 标准导出（从缓存数据重建，无需联网）
            from bibcheck.exporter import save_bibtex
            bib_path = output_dir / "verified.bib"
            save_bibtex(
                report, str(bib_path),
                mode=args.export_mode,
                include_doi=not args.no_doi,
                include_url=False,  # 正式论文不需要 URL
            )
            print(f"BibTeX 导出:   {bib_path} ({export_count} 条)")


def _run_web(args):
    """启动 Web 界面。"""
    from bibcheck.web.app import create_app
    app = create_app()
    print(f"BibCheck Web 界面启动: http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=True)


if __name__ == "__main__":
    main()
