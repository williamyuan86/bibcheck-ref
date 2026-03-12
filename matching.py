"""参考文献匹配算法。

基于标题相似度、作者重叠、年份匹配和 DOI 精确匹配的多信号评分。
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import List, Optional, Tuple

from bibcheck.models import APIResult, RawReference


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


def _extract_last_names(authors: List[str]) -> set:
    """提取作者姓氏集合。"""
    last_names = set()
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
            last_names.add(normalize_title(last))

    return last_names


def author_similarity(authors1: List[str], authors2: List[str]) -> float:
    """计算作者列表的相似度 (基于姓氏 Jaccard)。"""
    names1 = _extract_last_names(authors1)
    names2 = _extract_last_names(authors2)

    if not names1 or not names2:
        return 0.0

    intersection = names1 & names2
    union = names1 | names2

    return len(intersection) / len(union) if union else 0.0


def year_similarity(year1: Optional[int], year2: Optional[int]) -> float:
    """年份匹配评分。"""
    if year1 is None or year2 is None:
        return 0.5  # 缺失年份不扣分
    if year1 == year2:
        return 1.0
    if abs(year1 - year2) == 1:
        return 0.7  # 允许1年误差 (预印本 vs 正式发表)
    return 0.0


def compute_match_score(ref: RawReference, result: APIResult) -> Tuple[float, List[str]]:
    """计算引用与 API 结果的匹配分数。

    Returns:
        (score, discrepancies): 分数 0~1 和差异说明列表
    """
    discrepancies = []

    # DOI 精确匹配 -> 直接确认
    if ref.doi and result.doi:
        ref_doi = ref.doi.strip().lower()
        res_doi = result.doi.strip().lower()
        if ref_doi == res_doi:
            return 1.0, []
        # DOI 不同但都存在，可能是不同论文
        discrepancies.append(f"DOI mismatch: {ref.doi} vs {result.doi}")

    # 标题相似度 (权重 0.7)
    t_sim = title_similarity(ref.title, result.title)
    if t_sim < 0.5:
        discrepancies.append(f"Title similarity low: {t_sim:.2f}")

    # 作者相似度 (权重 0.2)
    a_sim = author_similarity(ref.authors, result.authors)
    if a_sim < 0.3 and ref.authors and result.authors:
        discrepancies.append(f"Author overlap low: {a_sim:.2f}")

    # 年份匹配 (权重 0.1)
    y_sim = year_similarity(ref.year, result.year)
    if y_sim < 0.5:
        discrepancies.append(f"Year mismatch: {ref.year} vs {result.year}")

    score = 0.7 * t_sim + 0.2 * a_sim + 0.1 * y_sim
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
