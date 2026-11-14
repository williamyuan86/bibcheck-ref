# 分级判定与误报详解

## 判定流程

对每条引用，先由 bibcheck 按 `0.7×标题 + 0.2×作者 + 0.1×年份` 打分，落入
`verified (≥0.80)` / `possible_match (≥0.50)` / `not_found`。本技能再对每条重算三个信号：

```
title_sim  = 0.7 × SequenceMatcher + 0.3 × token Jaccard      （标准化后）
author_cov = bib 姓氏被数据库名单覆盖的比例                     （容忍姓氏前缀）
year_gap   = |bib 年 − 数据库年|
```

然后按下表定级：

| 条件 | 级别 |
|---|---|
| bibcheck 判 not_found | 🔴 P0 |
| title_sim < 阈值 且（title_sim < 0.6 或 作者年份均相符） | 🟠 P1 |
| year_gap > 1 且 bib 年份更旧 | 🟠 P1 |
| author_cov < 阈值 且 < 0.5 | 🟠 P1 |
| 其余有字段差异（团队署名、预印本年、轻微作者出入） | 🟡 P2 |
| 无差异 | ✅ OK |

## 关键设计：为什么用覆盖率而不是 Jaccard

bibcheck 的 `author_similarity` 是 `|交集| / |并集|`。实测：

| 条目 | bib 作者数 | 数据库作者数 | Jaccard | 覆盖率 |
|---|---|---|---|---|
| brohan2023rt2 (RT-2) | 10 | 54 | 0.20 | **1.00** |
| khazatsky2024droid (DROID) | 10 | 98 | 0.11 | **1.00** |
| li2023behavior (BEHAVIOR-1K) | 10 | 35 | — | **1.00** |

同一批人，Jaccard 因分母被撑大而判 0.11~0.20，直接把综合分拉到 `possible_match`。
覆盖率只看「bib 里的人有没有出现在数据库」，不受名单长度影响。

## 四类必须识别的正常差异

### 1. 预印本 vs 正式发表

```
bib:  angelopoulos2024crc  year=2024  Conformal Risk Control
数据:  OpenAlex           year=2022  DOI 10.48550/arxiv.2208.02814
```

这是同一篇：arXiv 2022 预印，ICLR 2024 正式发表。代码规则：bib 年份**更新**且差 ≤3 年
→ 判 P2 并注明版本差异，不判错。

反向（bib 比数据库旧）则可能是引了过时版本，判 P1。

### 2. 团体署名

```
bib:  authors = {Qwen Team}
数据:  64 位个人作者
```

覆盖率 0.00，但这是团队论文的正常写法。代码用 `TEAM_PATTERN` 匹配
`team|group|collaboration|contributors|consortium`，命中则豁免，只提示无法逐一对齐。

### 3. 姓氏前缀

```
bib:  van Elteren, Ph.
数据:  Ph. van Elteren        → last_name 提取为 "elteren"
```

`"van elteren"` 不在 `{"elteren"}` 里，覆盖率算 0.00。`name_in_set()` 会剥离
`van/von/de/der/del/della/di/da/du/la/le/ter/ten/st` 后做核心词比对，两边都剥，
再比较。中文名、单名不受影响。

### 4. 超长作者名单

见上表。这是打分算法固有偏差，不是文献错误。报告里会写明「多属算法偏差」。

## 真阳性长什么样

### 标题被改写（P1）

```
bib:  BEHAVIOR-1K: A Benchmark for Embodied AI with 1,000 Everyday Activities...
真实:  BEHAVIOR-1K: A Human-Centered, Embodied AI Benchmark with 1,000 Everyday...
```

相似度 0.84。**作者 10/10 全覆盖、年份一致** → 人是同一批、年份也对，只差标题
→ 判定为抄错标题。这条 bibcheck 判 `verified`（0.72，但作者分高把总分顶上去），
本技能判 🟠 P1。这是最典型的「AI 生成引用」特征：文献真实存在，但标题是模型复述的。

### 论文改名（P1）

```
bib:  Sentinel: Failure Modes of Generative Robot Policies
真实:  Unpacking Failure Modes of Generative Policies: Runtime Monitoring of Consistency and Progress
```

相似度 0.50、作者覆盖 0.71（bib 多了 zhang、wu 两位）。早期预印本与终稿标题完全不同，
且作者有出入 → P1，需按终稿更正。

### 真·幽灵引用（P0）

`hoque2021thrifty` "ThriftyDAgger: Learning to Ask for Novice Human Assistance"
在 OpenAlex + CrossRef 均无匹配（最高分 0.41）。处理顺序：

1. 核对标题拼写（注意 American / British 拼写、连字符）
2. 追加 `--apis arxiv,dblp,semanticscholar` 重查
3. 仍无结果 → 该条极可能是模型编造的，删除或替换为真实文献

CoRL 2021 确有 ThriftyDAgger 一文，此类「真实存在但小众会议查不到」的情况，用
`--apis serpapi`（需 Key）走 Google Scholar 兜底最有效。

## 阈值调优

| 场景 | 建议 |
|---|---|
| 投稿前严格清理 | `--title-threshold 0.92 --author-threshold 0.90`，宁可多报 |
| 日常粗筛 | 默认 `0.85 / 0.80` |
| 大规模 bib（>500 条） | `--concurrency 5`，先跑 `--apis openalex` 单源，可疑项再多源复核 |

阈值只影响 P1/P2 的边界，不改变 P0。
