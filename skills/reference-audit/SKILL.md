---
name: reference-audit
description: 校验学术参考文献是否真实存在、元数据（标题/作者/年份/DOI/会议）是否准确。检查 .bib 文件或论文 PDF 的引用列表，交叉查询 OpenAlex、CrossRef、DBLP 等数据库，输出分级校准报告，区分「幽灵引用」与「抄错内容」。当需要核对参考文献、检查 bib 文件、排查 AI 生成的虚假引用、投稿前清理引用列表时使用。触发词：检查参考文献、参考文献校准、核对引用、bib 校验、引用验证、幽灵引用、虚假引用、verify references、reference audit。
agent_created: true
---

# 参考文献校准

## 用途

验证参考文献列表中的每一条是否**真实存在**、**元数据是否准确**。底层用
[bibcheck-ref](https://github.com/williamyuan86/bibcheck-ref) 做多源检索，本技能在其之上
补一层字段级审计——因为 bibcheck 的判定存在盲区（见下），只看它给的状态会漏掉真实错误。

## 为什么要额外做一层

`bibcheck` 的匹配分是 `0.7×标题 + 0.2×作者 + 0.1×年份`，且 **DOI 完全相同即判满分、
`discrepancies` 返回空**。因此：

| 盲区 | 后果 |
|---|---|
| DOI 或标题对得上，但作者/年份写错 | 仍判 `verified`，不报任何差异 |
| 标题被改写（漏副标题、换措辞） | 相似度卡在阈值上方，判 `verified` |
| 作者相似度用 Jaccard | bib 只列前 10 位、数据库返回 50~100 位，同一批人也被算成 0.2 |

`scripts/audit.py` 用**覆盖率**（bib 的姓氏有多少出现在数据库名单）替代 Jaccard，并逐项
比对标题/作者/年份，把这些盲区补上。

> **版本提示**：上述三条已在 bibcheck-ref **0.2.1**（commit `2021989`）上游修复。
> PyPI 上若仍是 0.2.0，本技能的二次审计是必要的补偿；若已装 0.2.1+，两边结论会一致，
> 技能的价值转为**业务分级**（P0/P1/P2）、团队署名与预印本年份的豁免规则、以及
> PDF 抽取质量检测——这些是上游没有的。用 `pip show bibcheck-ref | grep Version` 确认版本。

## 安装到 WorkBuddy

本技能随仓库发布，与库版本同步演进。安装或更新：

```bash
git clone https://github.com/williamyuan86/bibcheck-ref
cp -r bibcheck-ref/skills/reference-audit ~/.workbuddy/skills/
```

覆盖同名目录即可升级。`~/.workbuddy/skills/` 是用户级路径，装一次所有项目都能用。

技能与 `bibcheck-ref` 版本的对应关系由仓库维护：库改了匹配算法或数据结构，
同仓库的 `tests/test_skill.py` 会在 CI 里失败，避免技能悄悄失效。

## 前置条件

```bash
pip install bibcheck-ref
python -c "import bibcheck; print('ok')"    # 确认装的是哪个解释器
```

脚本首次运行若缺依赖会直接报错并给安装命令。**注意解释器隔离**：若 `python` 指向的
是未装 bibcheck 的环境（如系统 python 与 conda 环境混用），改用装过依赖的解释器绝对路径：

```bash
/path/to/python scripts/audit.py refs.bib
```

默认检索源是 OpenAlex + CrossRef（均无需 API Key）；DBLP 适合计算机领域、arXiv 适合预印本，
可按需追加。若需在服务器上跑（离线环境），先在该机器 `pip install bibcheck-ref`。

## 工作流

### 第 1 步：确认输入与环境

**优先用 `.bib` 文件**。先确认文件存在、条目数量合理：

```bash
grep -c "^@" refs.bib          # bib 条目数
```

> **PDF 输入有坑**：bibcheck 的 PDF 解析按行抓取，双栏排版下会把页码、正文行、
> `[10]` 这类引用序号混进标题。实测一篇 619KB 双栏论文只抽出 8 条碎片，且全部
> 匹配失败——此时的「未找到」是解析失败，不是幽灵引用。
> 脚本会检测这种情况并打 `[WARN] PDF 抽取质量差`，看到该告警就不要采信报告结论。
> 确需从 PDF 出发，先用 `pdftotext -layout paper.pdf - | sed -n '/^References/,$p'`
> 导出参考文献段，人工确认后再转成 bib。

### 第 2 步：运行校准

```bash
python scripts/audit.py refs.bib --output-dir audit-out
```

常用变体：

```bash
# 计算机领域加 DBLP
python scripts/audit.py refs.bib --apis openalex,crossref,dblp

# 只出 JSON，便于后续批量处理
python scripts/audit.py refs.bib --format json

# 走 OpenAlex polite pool，速率从 10/s 提到 100/s
python scripts/audit.py refs.bib --openalex-mailto you@example.com
```

耗时参考：73 条 × 2 源约 4 分钟；结果写入 SQLite 缓存（默认 30 天），重跑同一文件是秒级。
条目多时用 `--concurrency 5` 提速，但注意 Semantic Scholar 限制 1/s，容易 429。

### 第 3 步：按级别处理

| 级别 | 含义 | 处理动作 |
|---|---|---|
| 🔴 P0 未找到 | 所有检索源都查不到 | 高度疑似幽灵引用。先确认标题拼写，再换 `--apis arxiv,serpapi` 重查；仍查不到则必须删除或替换 |
| 🟠 P1 元数据不符 | 文献存在，但标题/作者/年份有错 | 按报告里的数据库值修正 bib 条目 |
| 🟡 P2 待确认 | 信息不全或温和不符 | 人工判断，多数是预印本年份差、团体署名、长作者名单导致的算法偏差 |
| ✅ OK | 字段一致 | 无需处理 |

退出码：`0` 无 P0/P1，`1` 存在 P0/P1，`2` 运行失败。便于接入 CI。

## 解读报告时必须知道的四类「正常差异」

这四种情况会被判 P2，但它们**通常不是错误**，不要盲目改 bib：

1. **预印本 vs 正式发表**：bib 写 ICLR 2024，数据库返回 arXiv 2022。若 bib 年份比数据库
   新且差 ≤3 年，报告会明确提示「预印本→正式发表」，保留 bib 的正式发表年即可。
2. **团体署名**：bib 写 `Qwen Team`，数据库列 64 位个人作者。覆盖率天然为 0，不算错。
3. **姓氏前缀**：`van Elteren` 与 `Elteren`、`de la Cruz` 与 `Cruz`。脚本已容忍，
   若仍报错说明是真的换了人。
4. **超长作者名单**：DROID 98 位作者、Open X-Embodiment 100 位。bib 通常只列前几位，
   Jaccard 分母被放大，属 bibcheck 打分算法的固有偏差。

反之，**标题相似度低但作者、年份都对得上**（报告里 `corroborated` 分支）是抄错标题的
强信号——人是同一批、年份也对，只是标题不同，基本可以确定是笔误。

### 第 4 步：按需自动修复（可选）

确认报告后，可让技能按数据库记录生成修正版：

```bash
# 默认只修标题和明确过时的年份，输出 <name>.fixed.bib，不动原文件
python scripts/audit.py refs.bib --fix

# 顺带补全缺失的 DOI
python scripts/audit.py refs.bib --fix --fix-fields title,year,doi

# 直接覆盖原文件（会先备份为 refs.bib.bak）
python scripts/audit.py refs.bib --fix --in-place
```

**修什么、不修什么** —— 这是安全边界，不要随意放宽：

| 字段 | 默认 | 触发条件 |
|---|---|---|
| `title` | ✅ | 相似度 < 0.95 才改；只差大小写/标点的保持不动，避免破坏作者的排版意图 |
| `year` | ✅ | 仅当 bib 比数据库**旧**；bib 更新且差 ≤3 年视为预印本，不修 |
| `doi` | ❌ | 需显式 `--fix-fields ...,doi`；只在 bib 缺 DOI 时补，不覆盖已有值 |
| `author` | ❌ | **永不自动改**：数据库返回完整名单（RT-2 54 人、DROID 98 人），且姓名格式转换易错 |
| `venue` | ❌ | **永不自动改**：期刊/会议名在数据库里多为缩写，覆盖反而降质 |

P0（未找到）**永远不修**——数据库里没有可信来源，改了就是编造。

实现是「外科手术式替换」：定位目标字段的值区间，只换值，注释、字段顺序、
手工对齐的缩进全部保留。实测 73 条的 bib 只改动 2 行，其余 71 条一字未动。

修复后建议再跑一次校验确认收敛：

```bash
python scripts/audit.py out/refs.fixed.bib
# 预期：P1 归零，P2 可能因作者名单问题保留
```

## 参数速查

| 参数 | 默认 | 说明 |
|---|---|---|
| `--apis` | `openalex,crossref` | 逗号分隔，可选 `dblp,semanticscholar,arxiv,opencitations,serpapi` |
| `--output-dir` | `reference-audit-output` | 输出目录 |
| `--format` | `both` | `md` / `json` / `both` |
| `--concurrency` | `3` | 并发请求数 |
| `--no-cache` | 关闭 | 强制重新查询 |
| `--title-threshold` | `0.85` | 标题相似度阈值，低于此值判为改写 |
| `--author-threshold` | `0.80` | 作者覆盖率阈值 |
| `--openalex-mailto` | 环境变量 | polite pool 邮箱 |
| `--fix` | 关闭 | 生成修正后的 bib |
| `--fix-fields` | `title,year` | 要修的字段，可加 `doi` |
| `--in-place` | 关闭 | 覆盖原文件（先备份 `.bak`） |

阈值调低会提高召回、增加误报；调高反之。投稿前的严格模式可用
`--title-threshold 0.92 --author-threshold 0.9`。

## 产出

- `<name>.audit.md`：分级报告，含每条问题条目的 bib 值 vs 数据库值对照、DOI、链接
- `<name>.audit.json`：结构化结果，字段 `level / status / score / problems / bib / api`
- `<name>.fixed.bib`：修正后的 bib（仅 `--fix`）
- `<name>.fix.md`：逐字段变更清单，含原值、更正后、依据

## 资源

- `scripts/audit.py`：主脚本，封装 bibcheck + 字段级审计
- `references/interpretation.md`：分级判定规则、阈值含义、误报案例详解
