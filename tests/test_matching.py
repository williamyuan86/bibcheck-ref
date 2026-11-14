"""matching 模块回归测试。

覆盖 v0.2.1 修复的四个问题：
    1. 作者相似度 Jaccard → 覆盖率（长名单不再被误判）
    2. 姓氏前缀容忍（van Elteren vs Elteren）
    3. DOI 命中后仍逐项核对字段（作者/年份抄错不再被吞掉）
    4. 标题改写可被检出

运行：
    python tests/test_matching.py
"""

import os
import sys
import unittest

# 允许直接从源码树导入：仓库目录名是 bibcheck-ref，而包名是 bibcheck，
# 因此在父目录建一个同名软链后把父目录加入 sys.path 即可（见 tests/README 或 CI 配置）。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

try:
    from bibcheck.models import APIResult, RawReference
    from bibcheck.matching import (
        AUTHOR_COVERAGE_FLOOR,
        TITLE_SIMILARITY_FLOOR,
        author_coverage,
        author_similarity,
        collect_discrepancies,
        compute_match_score,
        find_best_match,
        title_similarity,
        year_similarity,
    )
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        f"无法导入 bibcheck：{exc}\n"
        "请在父目录创建软链后重试：\n"
        "  mkdir -p /tmp/bibtest && ln -sfn <repo> /tmp/bibtest/bibcheck\n"
        "  PYTHONPATH=/tmp/bibtest python tests/test_matching.py"
    )


def make_ref(**kwargs):
    defaults = dict(cite_key="test2024", title="A Test Paper", authors=[], year=None)
    defaults.update(kwargs)
    return RawReference(**defaults)


def make_api(**kwargs):
    defaults = dict(source="openalex", title="A Test Paper", authors=[], year=None)
    defaults.update(kwargs)
    return APIResult(**defaults)


class TestAuthorCoverage(unittest.TestCase):
    """作者覆盖率：这是本次修复的核心。"""

    def test_long_author_list_not_penalized(self):
        """RT-2 场景：bib 列 10 位，数据库 54 位。

        旧实现用 Jaccard，分母是并集（54），得分只有 0.19，
        导致正确引用被判「待确认」。覆盖率应以 bib 为分母，得 1.0。
        """
        bib_authors = [
            "Brohan, Anthony", "Brown, Noah", "Carbajal, Justice",
            "Chebotar, Yevgen", "Chen, Xi", "Choromanski, Krzysztof",
            "Ding, Tianli", "Driess, Danny", "Dubey, Avinava", "Finn, Chelsea",
        ]
        api_authors = [f"Author{i} Last{i}" for i in range(44)] + [
            "Anthony Brohan", "Noah Brown", "Justice Carbajal", "Yevgen Chebotar",
            "Xi Chen", "Krzysztof Choromanski", "Tianli Ding", "Danny Driess",
            "Avinava Dubey", "Chelsea Finn",
        ]
        self.assertEqual(author_coverage(bib_authors, api_authors), 1.0)

    def test_prefix_tolerant(self):
        """van Elteren vs Elteren 应视为同一人。"""
        self.assertEqual(
            author_coverage(["van Elteren, Ph."], ["Ph. van Elteren"]), 1.0
        )
        self.assertEqual(
            author_coverage(["de la Cruz, Juan"], ["Juan de la Cruz"]), 1.0
        )

    def test_wrong_authors_score_zero(self):
        """作者完全对不上时应为 0，不能因为覆盖率宽松而放过。"""
        self.assertEqual(
            author_coverage(["Smith, John", "Doe, Jane"], ["Wang, Wei", "Li, Ming"]), 0.0
        )

    def test_partial_overlap(self):
        """5 人对 3 人命中 -> 0.6。"""
        cov = author_coverage(
            ["A One", "B Two", "C Three", "D Four", "E Five"],
            ["A One", "B Two", "C Three", "X Nine"],
        )
        self.assertAlmostEqual(cov, 0.6, places=4)

    def test_empty_bib_authors_is_neutral(self):
        """bib 没写作者时不应扣分（返回 1.0 表示无从判断）。"""
        self.assertEqual(author_coverage([], ["Someone Else"]), 1.0)

    def test_author_similarity_alias(self):
        """author_similarity 保留旧名，语义应等同覆盖率。"""
        self.assertEqual(
            author_similarity(["Brohan, Anthony"], ["Anthony Brohan"]), 1.0
        )


class TestDoiBranch(unittest.TestCase):
    """DOI 命中不等于字段正确 —— 这是最隐蔽的盲区。"""

    def test_doi_hit_still_reports_year_mismatch(self):
        """DOI 相同但年份抄错，必须同时给出满分和差异。"""
        ref = make_ref(doi="10.1000/xyz", year=2024, authors=["Brohan, Anthony"])
        api = make_api(doi="10.1000/xyz", year=2019, authors=["Anthony Brohan"])
        score, discrepancies = compute_match_score(ref, api)
        self.assertEqual(score, 1.0)                      # 存在性确定
        self.assertTrue(any("Year mismatch" in d for d in discrepancies))

    def test_doi_hit_clean_has_no_discrepancy(self):
        """DOI 命中且字段一致时不应产生噪声。"""
        ref = make_ref(doi="10.1000/xyz", year=2024, authors=["Brohan, Anthony"])
        api = make_api(doi="10.1000/xyz", year=2024, authors=["Anthony Brohan"])
        score, discrepancies = compute_match_score(ref, api)
        self.assertEqual(score, 1.0)
        self.assertEqual(discrepancies, [])

    def test_doi_mismatch_is_reported(self):
        ref = make_ref(doi="10.1000/aaa")
        api = make_api(doi="10.1000/bbb")
        _, discrepancies = compute_match_score(ref, api)
        self.assertTrue(any("DOI mismatch" in d for d in discrepancies))


class TestTitleAndYear(unittest.TestCase):
    def test_rewritten_title_detected(self):
        """BEHAVIOR-1K 案例：漏掉副标题应被检出。"""
        bib = "BEHAVIOR-1K: A Benchmark for Embodied AI with 1,000 Everyday Activities and Realistic Simulation"
        real = "BEHAVIOR-1K: A Human-Centered, Embodied AI Benchmark with 1,000 Everyday Activities and Realistic Simulation"
        sim = title_similarity(bib, real)
        self.assertLess(sim, TITLE_SIMILARITY_FLOOR)
        self.assertGreater(sim, 0.7)  # 但不至于低到判成完全不同的论文

    def test_identical_title(self):
        self.assertEqual(title_similarity("Deep Learning", "Deep Learning"), 1.0)

    def test_title_with_latex_and_punctuation(self):
        self.assertGreater(
            title_similarity(r"Deep {Learning}", "Deep-Learning!"), 0.9
        )

    def test_year_similarity_tiers(self):
        self.assertEqual(year_similarity(2020, 2020), 1.0)
        self.assertEqual(year_similarity(2020, 2021), 0.7)
        self.assertEqual(year_similarity(2020, 2023), 0.0)
        self.assertEqual(year_similarity(None, 2020), 0.5)


class TestDiscrepancies(unittest.TestCase):
    def test_no_false_positive_on_matching_fields(self):
        ref = make_ref(title="Conformal Risk Control", authors=["Angelopoulos, Anastasios"], year=2022)
        api = make_api(title="Conformal Risk Control", authors=["Anastasios N. Angelopoulos"], year=2022)
        self.assertEqual(collect_discrepancies(ref, api), [])

    def test_low_coverage_flagged(self):
        ref = make_ref(authors=["Smith, John", "Doe, Jane", "Roe, Rick"])
        api = make_api(authors=["Smith, John"])
        d = collect_discrepancies(ref, api)
        self.assertTrue(any("Author coverage low" in x for x in d))


class TestFindBestMatch(unittest.TestCase):
    def test_picks_highest_score(self):
        ref = make_ref(title="Exact Match Title", year=2020)
        good = make_api(title="Exact Match Title", year=2020, source="openalex")
        bad = make_api(title="Totally Different Subject", year=1990, source="crossref")
        best, score, _, all_matches = find_best_match(ref, [bad, good])
        self.assertIs(best, good)
        self.assertGreater(score, 0.9)
        self.assertEqual(len(all_matches), 2)
        self.assertEqual(all_matches[0][1] >= all_matches[1][1], True)

    def test_empty_results(self):
        best, score, discreps, matches = find_best_match(make_ref(), [])
        self.assertIsNone(best)
        self.assertEqual(score, 0.0)
        self.assertEqual(discreps, [])
        self.assertEqual(matches, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
