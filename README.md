# BibCheck

**参考文献存在性验证工具** — 通过学术数据库 API 批量验证 BibTeX / PDF 中的参考文献是否真实存在。

写论文时，参考文献可能因为复制粘贴、AI 生成等原因包含不存在的"幽灵引用"。BibCheck 自动交叉查询多个学术数据库，帮你快速发现问题引用。

## Features

- **多源交叉验证**：支持 OpenAlex、CrossRef、Semantic Scholar、DBLP、arXiv、OpenCitations、SerpAPI (Google Scholar) 共 7 个数据源
- **智能查询策略**：有 DOI 的引用走精确查询，无 DOI 的逐条搜索；支持级联 (cascade) 和并行 (parallel) 两种模式
- **输入格式**：`.bib` 文件和 PDF（自动从 PDF 提取参考文献列表）
- **输出报告**：Markdown 和 HTML 双格式报告，清晰展示验证 / 待确认 / 未找到
- **BibTeX 导出**：将已验证引用导出为干净的 `.bib` 文件，支持 DBLP 官方格式
- **SQLite 缓存**：避免重复查询，默认 30 天有效期
- **Web 界面**：内置 Flask Web UI，拖拽上传即可使用
- **YAML 配置**：可通过 `bibcheck.yaml` 自定义 API 选择、速率限制、匹配阈值等

## Agent 技能（reference-audit）

仓库同时提供面向 AI agent 的技能封装 `skills/reference-audit/`，把「存在性验证」升级为
「分级校准」：结果分成 **P0 未找到 / P1 元数据不符 / P2 待确认 / OK** 四级，并给出逐字段的
bib 值 vs 数据库值对照，附带团队署名、预印本年份、姓氏前缀等业务豁免规则。

```bash
git clone https://github.com/williamyuan86/bibcheck-ref
cp -r bibcheck-ref/skills/reference-audit ~/.workbuddy/skills/
```

技能与库同仓维护：`tests/test_skill.py` 在 CI 里作为独立 job 运行，库的接口或数据结构一变，
技能测试就会失败，不会出现「技能悄悄失效但没人知道」的情况。详细说明见
`skills/reference-audit/SKILL.md`。

## Installation

```bash
pip install bibcheck-ref
```

## Quick Start

### CLI

```bash
# 验证 .bib 文件，输出 Markdown + HTML 报告
bibcheck verify references.bib

# 验证 PDF 中的参考文献
bibcheck verify paper.pdf

# 指定 API 和输出目录
bibcheck verify refs.bib --apis openalex,crossref,dblp --output-dir results/

# 导出已验证引用为干净 BibTeX
bibcheck verify refs.bib --export-bib

# 使用 DBLP 官方格式导出（格式最规范）
bibcheck verify refs.bib --export-dblp

# 启动 Web 界面
bibcheck web --port 8765
```

### Python API

```python
from bibcheck.config import BibCheckConfig
from bibcheck.verifier import BibVerifier

config = BibCheckConfig()
verifier = BibVerifier(config)
report = verifier.verify_file("references.bib")
verifier.close()

for r in report.results:
    print(f"[{r.status}] {r.reference.cite_key}: {r.reference.title}")
```

## CLI Options

```
bibcheck verify <input_file> [options]

  --format {md,html,both}     报告格式 (默认: both)
  --output-dir DIR             输出目录 (默认: output/bibcheck)
  --apis API1,API2,...         使用的 API (默认: openalex,crossref,semanticscholar)
  --concurrency N              并发请求数 (默认: 3)
  --no-cache                   禁用缓存
  --export-bib                 导出已验证引用为 .bib
  --export-dblp                使用 DBLP 官方 BibTeX 格式导出
  --export-mode {verified,verified_and_possible,all}
                               导出范围 (默认: verified)
  --no-doi                     导出时不包含 DOI 字段
  --serpapi-key KEY            SerpAPI key (或设置 SERPAPI_KEY 环境变量)
  --openalex-mailto EMAIL      OpenAlex polite pool 邮箱 (或设置 OPENALEX_MAILTO)
  --config FILE                YAML 配置文件路径
  -v, --verbose                详细输出
```

## Configuration

创建 `bibcheck.yaml`：

```yaml
apis:
  - openalex
  - crossref
  - semanticscholar
  - dblp

search_strategy: cascade  # cascade | parallel
concurrency: 5
cache_ttl_days: 30

verified_threshold: 0.80
possible_threshold: 0.50
```

## Supported APIs

| API | 需要 Key | 速率限制 | 说明 |
|-----|---------|---------|------|
| OpenAlex | 否 (邮箱可选) | 10/s (polite: 100/s) | 覆盖面最广 |
| CrossRef | 否 | 5/s | DOI 解析权威 |
| Semantic Scholar | 否 | 1/s | 支持批量查询 |
| DBLP | 否 | 1/s | 计算机科学领域 |
| arXiv | 否 | 0.33/s | 预印本 |
| OpenCitations | 否 | 10/s | 开放引用数据 |
| SerpAPI | 是 | 1/s | Google Scholar 代理 |

## 变更记录

### 0.2.1

修复三处会导致「抄错的引用被判为已验证」的匹配缺陷：

1. **作者相似度改用覆盖率**。原实现用 Jaccard，分母是并集；bib 通常只列前 10 位作者，而数据库返回完整名单（RT-2 是 54 位、DROID 是 98 位），分母被撑大后同一批人也只得 0.11~0.20 分，大量正确引用被误判为「待确认」。
2. **DOI 命中后仍逐项核对字段**。原实现在 DOI 完全相同时直接返回满分且差异列表为空，导致「DOI 对、但作者或年份抄错」这一类最隐蔽的错误完全不报。
3. **报告新增「已验证但字段存疑」章节**。原实现只展示「待确认」条目的 discrepancies，`verified` 条目的差异被丢弃。

另修复姓氏前缀处理：`van Elteren` 与 `Elteren` 不再被当作两个不同的人。

实测一份 73 条的 bib：已验证条目从 67 增至 70（消除 3 例误判），同时新暴露 3 条此前被隐藏的字段错误。新增 `tests/test_matching.py`（17 个用例）。

## License

MIT
