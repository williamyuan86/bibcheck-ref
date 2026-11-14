"""reference-audit 技能的回归测试。

技能是 bibcheck 的另一种产品形态（面向 agent 的封装），必须和库一起演进，
否则上游改接口、技能悄悄失效，用户只会看到「验证结果不对」而不知道为什么。

这里不访问任何学术 API：只测纯逻辑（分级判定、报告渲染、PDF 噪声检测），
所以能在 CI 里稳定跑。

运行：
    python tests/test_skill.py
"""

import importlib.util
import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_DIR = os.path.join(REPO_ROOT, "skills", "reference-audit")
AUDIT_PATH = os.path.join(SKILL_DIR, "scripts", "audit.py")

sys.path.insert(0, REPO_ROOT)


def load_audit_module():
    """按文件路径加载技能脚本（脚本不在包内，无法直接 import）。

    必须先注册到 sys.modules：Python 3.10+ 的 @dataclass 在处理注解时会执行
    sys.modules.get(cls.__module__).__dict__，未注册的模块会拿到 None 并抛
    AttributeError: 'NoneType' object has no attribute '__dict__'。
    """
    spec = importlib.util.spec_from_file_location("skill_audit", AUDIT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["skill_audit"] = module
    spec.loader.exec_module(module)
    return module


try:
    audit = load_audit_module()
    from bibcheck.models import APIResult, RawReference, VerificationResult
except Exception as exc:  # pragma: no cover
    raise SystemExit(
        f"无法加载技能或 bibcheck：{exc}\n"
        "请先在仓库根目录执行 pip install -e ."
    )


def make_result(ref, status, score, best=None):
    return VerificationResult(
        reference=ref,
        status=status,
        match_score=score,
        best_match=best,
        all_matches=[],
        discrepancies=[],
    )


class TestSkillFiles(unittest.TestCase):
    """技能包结构：WorkBuddy 只认这套约定，缺一个文件技能就装不上。"""

    def test_required_files_exist(self):
        for rel in ("SKILL.md", "scripts/audit.py", "references/interpretation.md"):
            self.assertTrue(
                os.path.exists(os.path.join(SKILL_DIR, rel)), f"缺少 {rel}"
            )

    def test_skill_md_frontmatter(self):
        with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---"), "SKILL.md 必须以 YAML frontmatter 开头")
        head = text.split("---")[1]
        self.assertIn("name:", head)
        self.assertIn("description:", head)
        # WorkBuddy 要求 agent_created 标记，否则后续无法通过工具修改该技能
        self.assertIn("agent_created: true", head)

    def test_skill_name_matches_directory(self):
        with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as fh:
            head = fh.read().split("---")[1]
        name_line = [l for l in head.splitlines() if l.strip().startswith("name:")][0]
        self.assertEqual(name_line.split(":", 1)[1].strip(), "reference-audit")


class TestClassification(unittest.TestCase):
    """分级是技能的核心价值，四个级别各测一条。"""

    def test_not_found_is_p0(self):
        ref = RawReference(cite_key="ghost", title="A Paper That Never Existed", year=2021)
        finding = audit.classify(ref, make_result(ref, "not_found", 0.41))
        self.assertEqual(finding.level, audit.P0)

    def test_rewritten_title_with_matching_authors_is_p1(self):
        """作者年份都对、只差标题 —— 典型的抄错标题，必须判 P1。"""
        ref = RawReference(
            cite_key="behavior",
            title="BEHAVIOR-1K: A Benchmark for Embodied AI with 1,000 Everyday Activities",
            authors=["Li, Chengshu", "Zhang, Ruohan"],
            year=2023,
        )
        best = APIResult(
            source="openalex",
            title="BEHAVIOR-1K: A Human-Centered, Embodied AI Benchmark with 1,000 Everyday Activities",
            authors=["Chengshu Li", "Ruohan Zhang"],
            year=2023,
        )
        finding = audit.classify(ref, make_result(ref, "verified", 0.86, best))
        self.assertEqual(finding.level, audit.P1)
        self.assertTrue(any("标题" in p for p in finding.problems))

    def test_team_author_is_p2_not_p1(self):
        """团体署名 vs 个人名单是正常差异，不能判成错误。"""
        ref = RawReference(
            cite_key="qwen", title="Qwen3-VL Technical Report",
            authors=["Qwen Team"], year=2025,
        )
        best = APIResult(
            source="openalex", title="Qwen3-VL Technical Report",
            authors=["Bai, Shuai", "Cai, Yuxuan", "Chen, Ruizhe"], year=2025,
        )
        finding = audit.classify(ref, make_result(ref, "verified", 0.95, best))
        self.assertEqual(finding.level, audit.P2)

    def test_preprint_year_gap_is_p2(self):
        """bib 年份更新且差 ≤3 年，属预印本→正式发表，不判错。"""
        ref = RawReference(
            cite_key="crc", title="Conformal Risk Control",
            authors=["Angelopoulos, Anastasios"], year=2024,
        )
        best = APIResult(
            source="openalex", title="Conformal Risk Control",
            authors=["Anastasios N. Angelopoulos"], year=2022,
        )
        finding = audit.classify(ref, make_result(ref, "verified", 0.90, best))
        self.assertEqual(finding.level, audit.P2)

    def test_clean_entry_is_ok(self):
        ref = RawReference(
            cite_key="ok", title="Deep Residual Learning for Image Recognition",
            authors=["He, Kaiming"], year=2016,
        )
        best = APIResult(
            source="openalex", title="Deep Residual Learning for Image Recognition",
            authors=["Kaiming He"], year=2016,
        )
        finding = audit.classify(ref, make_result(ref, "verified", 1.0, best))
        self.assertEqual(finding.level, audit.OK)

    def test_p0_has_no_api_values(self):
        ref = RawReference(cite_key="g", title="Ghost", year=2020)
        finding = audit.classify(ref, make_result(ref, "not_found", 0.0))
        self.assertEqual(finding.api_values, {})


class TestReportRendering(unittest.TestCase):
    def _findings(self):
        ref0 = RawReference(cite_key="ghost", title="Ghost Paper", year=2020)
        f0 = audit.classify(ref0, make_result(ref0, "not_found", 0.0))

        ref1 = RawReference(
            cite_key="bad", title="Short Title", authors=["Li, Chengshu"], year=2023,
        )
        best1 = APIResult(
            source="openalex",
            title="Short Title: A Much Longer Subtitle That Was Dropped",
            authors=["Chengshu Li"], year=2023,
        )
        f1 = audit.classify(ref1, make_result(ref1, "verified", 0.9, best1))

        findings = [f0, f1]
        findings.sort(key=lambda f: (audit.LEVEL_ORDER[f.level], -f.score))
        return findings

    def test_markdown_contains_sections(self):
        findings = self._findings()
        md = audit.render_markdown(None, findings, "refs.bib", "openalex,crossref")
        self.assertIn("参考文献校准报告", md)
        self.assertIn("未找到", md)
        self.assertIn("ghost", md)
        self.assertIn("元数据不符", md)

    def test_markdown_counts_match_findings(self):
        findings = self._findings()
        md = audit.render_markdown(None, findings, "refs.bib", "openalex")
        p0 = sum(1 for f in findings if f.level == audit.P0)
        self.assertIn(f"| 🔴 未找到 | {p0} |", md)


class TestPdfQualityGuard(unittest.TestCase):
    """PDF 抽取质量检测：双栏排版会把页码和正文混进标题。"""

    def test_detects_column_noise(self):
        ref = RawReference(
            cite_key="pdf_ref_1",
            title="769\n712 forcement learning with action chunking",
            year=2025,
        )
        finding = audit.classify(ref, make_result(ref, "not_found", 0.0))
        noisy, keys = audit.pdf_extraction_quality([finding])
        self.assertEqual(noisy, 1)
        self.assertEqual(keys, ["pdf_ref_1"])

    def test_clean_title_not_flagged(self):
        ref = RawReference(
            cite_key="pdf_ref_2",
            title="Attention Is All You Need",
            year=2017,
        )
        finding = audit.classify(ref, make_result(ref, "not_found", 0.0))
        noisy, _ = audit.pdf_extraction_quality([finding])
        self.assertEqual(noisy, 0)


class TestHelperFunctions(unittest.TestCase):
    def test_norm_and_similarity(self):
        self.assertEqual(audit.similarity("Deep Learning", "Deep Learning"), 1.0)
        self.assertGreater(audit.similarity("Deep {Learning}", "Deep-Learning!"), 0.9)

    def test_last_name_formats(self):
        self.assertEqual(audit.last_name("Brohan, Anthony"), "brohan")
        self.assertEqual(audit.last_name("Anthony Brohan"), "brohan")

    def test_author_prefix_tolerance(self):
        cov, missing = audit.author_coverage(
            ["van Elteren, Ph."], ["Ph. van Elteren"]
        )
        self.assertEqual(cov, 1.0)
        self.assertEqual(missing, [])

    def test_team_author_detection(self):
        self.assertTrue(audit.is_team_author(["Qwen Team"]))
        self.assertTrue(audit.is_team_author(["Open X-Embodiment Collaboration"]))
        self.assertFalse(audit.is_team_author(["Smith, John", "Doe, Jane"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
