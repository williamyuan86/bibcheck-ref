"""参考文献匹配算法。

基于标题相似度、作者覆盖度、年份匹配和 DOI 精确匹配的多信号评分。

两个设计取舍（v0.2.1 修正）：

1. **作者用「覆盖率」而不是 Jaccard。**
   bib 条目通常只列前 10 位作者，而数据库返回完整名单——大型合作项目可达
   50~100 位（RT-2 是 54 位，DROID 是 98 位）。Jaccard 的分母是并集，会被长名单
   撑大，同一批人也只能得 0.11~0.20 分，把大量正确引用误判成「待确认」。
   覆盖率只问「bib 里的作者有多少能在数据库名单中找到」，不受名单长度影响。

2. **DOI 命中时仍然逐项核对字段。**
   DOI 是文献的唯一标识，命中即可确认「这篇文献存在」，但不能证明「这条 bib 没抄错」。
   DOI 对、作者或年份写错的情况真实存在（常见于从别的论文转引）。因此 DOI 命中
   仍返回 1.0 分（存在性确定），但差异列表照常填充，交给报告层展示。
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import List, Optional, Tuple

from bibcheck.models import APIResult, RawReference

# 标题相似度低于此值即视为「被改写」（漏副标题、换措辞、记错）
TITLE_SIMILARITY_FLOOR = 0.85

# bib 作者在数据库名单中的覆盖率低于此值，视为作者可疑
AUTHOR_COVERAGE_FLOOR = 0.80

# 荷兰/德语/法语姓氏前缀。数据库与 bib 常常一边带、一边不带
# （"van Elteren" vs "Elteren"），不剥离就会把同一人判成 0 覆盖。
NAME_PREFIXES = frozenset({
    "van", "von", "de", "der", "den", "del", "della", "di", "da",
    "du", "la", "le", "ter", "ten", "st", "dos", "das",
})


def normalize_title(title: str) -> str:
    """标准化标题用于比较。"""
    if not title:
        return ""

    t = title.lower()

    # 去除 LaTeX 残留
    t = re.sub(r"\\[a-zA-Z]+\s*", "", t)
    t = t.replace("{", "").replace("}", "")

    # Unicode 规范化 (去掉变音符号)
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))

    # 去除标点
    t = re.sub(r"[^\w\s]", " ", t)

    # 压缩空白
    t = re.sub(r"\s+", " ", t).strip()

    return t


def title_similarity(title1: str, title2: str) -> float:
    """计算两个标题的相似度 (0.0 ~ 1.0)。"""
    t1 = normalize_title(title1)
    t2 = normalize_title(title2)

    if not t1 or not t2:
        return 0.0

    # 精确匹配
    if t1 == t2:
        return 1.0

    # SequenceMatcher 比率
    seq_ratio = SequenceMatcher(None, t1, t2).ratio()

    # Token Jaccard 补充
    tokens1 = set(t1.split())
    tokens2 = set(t2.split())
    if tokens1 and tokens2:
        jaccard = len(tokens1 & tokens2) / len(tokens1 | tokens2)
    else:
        jaccard = 0.0

    # 取两者加权平均 (SequenceMatcher 更准确，权重更高)
    return 0.7 * seq_ratio + 0.3 * jaccard


def _extract_last_names(authors: List[str]) -> List[str]:
    """提取作者姓氏列表，保持原有顺序（覆盖率的分母依赖它）。"""
    last_names: List[str] = []
    for author in authors:
        if not author:
            continue

        # 处理 "Last, First" 和 "First Last" 两种格式
        if "," in author:
            last = author.split(",")[0].strip()
        else:
            parts = author.strip().split()
            last = parts[-1] if parts else ""

        if last:
            last_names.append(normalize_title(last))

    return last_names


def _core_name(name: str) -> str:
    """剥离姓氏前缀，得到用于比对的核心词。

    "van elteren" -> "elteren"；"de la cruz" -> "cruz"；"smith" -> "smith"。
    """
    tokens = [t for t in name.split() if t]
    if not tokens:
        return ""
    core = [t for t in tokens if t not in NAME_PREFIXES]
    return " ".join(core) if core else " ".join(tokens)


def _name_matches(target: str, pool: set) -> bool:
    """判断姓氏是否出现在集合中，容忍前缀差异。"""
    if not target:
        return True
    if target in pool:
        return True

    core = _core_name(target)
    if core and core in pool:
        return True

    # 池子里也逐个剥前缀比较，处理「一边带前缀一边不带」的任意组合
    for candidate in pool:
        if candidate and _core_name(candidate) == core:
            return True

    return False


def author_coverage(
    reference_authors: List[str], api_authors: List[str]
) -> float:
    """计算 bib 作者被数据库名单覆盖的比例 (0.0 ~ 1.0)。

    分母是 bib 自己的作者数，因此数据库返回多少位都不影响结果——这正是
    它比 Jaccard 更适合「bib 只列前几位」场景的原因。
    """
    ref_names = [n for n in _extract_last_names(reference_authors) if n]
    if not ref_names:
        return 1.0

    api_pool = {n for n in _extract_last_names(api_authors) if n}
    if not api_pool:
        return 0.0

    matched = sum(1 for n in ref_names if _name_matches(n, api_pool))
    return matched / len(ref_names)


def author_similarity(authors1: List[str], authors2: List[str]) -> float:
    """作者相似度。

    保留此函数名以维持 API 兼容；语义已从 Jaccard 改为覆盖率，
    即以 authors1（通常是 bib 侧）为基准，看有多少能在 authors2 中找到。
    """
    return author_coverage(authors1, authors2)


def year_similarity(year1: Optional[int], year2: Optional[int]) -> float:
    """年份匹配评分。"""
    if year1 is None or year2 is None:
        return 0.5  # 缺失年份不扣分
    if year1 == year2:
        return 1.0
    if abs(year1 - year2) == 1:
        return 0.7  # 允许1年误差 (预印本 vs 正式发表)
    return 0.0


def collect_discrepancies(ref: RawReference, result: APIResult) -> List[str]:
    """逐项比对字段，返回可直接展示给用户的差异说明。

    与打分解耦：打分用较宽的口径（避免格式噪声压分），这里用较严的口径
    （宁可提示，交给用户判断）。
    """
    discrepancies: List[str] = []

    if ref.title and result.title:
        t_sim = title_similarity(ref.title, result.title)
        if t_sim < TITLE_SIMILARITY_FLOOR:
            discrepancies.append(f"Title similarity low: {t_sim:.2f}")

    if ref.authors and result.authors:
        coverage = author_coverage(ref.authors, result.authors)
        if coverage < AUTHOR_COVERAGE_FLOOR:
            discrepancies.append(f"Author coverage low: {coverage:.2f}")

    if ref.year is not None and result.year is not None:
        if abs(int(ref.year) - int(result.year)) > 1:
            discrepancies.append(f"Year mismatch: {ref.year} vs {result.year}")

    return discrepancies


def compute_match_score(ref: RawReference, result: APIResult) -> Tuple[float, List[str]]:
    """计算引用与 API 结果的匹配分数。

    Returns:
        (score, discrepancies): 分数 0~1 和差异说明列表
    """
    discrepancies: List[str] = []

    # DOI 精确匹配 -> 文献存在性确认
    if ref.doi and result.doi:
        ref_doi = ref.doi.strip().lower()
        res_doi = result.doi.strip().lower()
        if ref_doi == res_doi:
            # 存在性无疑，但作者/年份/标题仍可能抄错，差异照常收集
            return 1.0, collect_discrepancies(ref, result)
        # DOI 不同但都存在，可能是不同论文
        discrepancies.append(f"DOI mismatch: {ref.doi} vs {result.doi}")

    # 标题相似度 (权重 0.7)
    t_sim = title_similarity(ref.title, result.title)

    # 作者覆盖度 (权重 0.2)
    a_cov = author_coverage(ref.authors, result.authors)

    # 年份匹配 (权重 0.1)
    y_sim = year_similarity(ref.year, result.year)

    score = 0.7 * t_sim + 0.2 * a_cov + 0.1 * y_sim

    # 差异列表用严格口径单独收集，不复用打分过程中的中间值
    discrepancies.extend(collect_discrepancies(ref, result))

    return score, discrepancies


def find_best_match(
    ref: RawReference,
    api_results: List[APIResult],
) -> Tuple[Optional[APIResult], float, List[str], List[Tuple[APIResult, float]]]:
    """在所有 API 结果中找到最佳匹配。

    Returns:
        (best_match, best_score, discrepancies, all_scored_matches)
    """
    if not api_results:
        return None, 0.0, [], []

    scored = []
    for result in api_results:
        score, discreps = compute_match_score(ref, result)
        scored.append((result, score, discreps))

    # 按分数降序排序
    scored.sort(key=lambda x: x[1], reverse=True)

    best_result, best_score, best_discreps = scored[0]
    all_matches = [(r, s) for r, s, _ in scored]

    return best_result, best_score, best_discreps, all_matches
