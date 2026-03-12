"""BibCheck 数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class RawReference:
    """从 bib/PDF 中解析出的原始引用条目。"""

    cite_key: str
    title: str
    authors: List[str] = field(default_factory=list)
    year: Optional[int] = None
    doi: Optional[str] = None
    journal: Optional[str] = None
    booktitle: Optional[str] = None
    volume: Optional[str] = None
    number: Optional[str] = None
    pages: Optional[str] = None
    url: Optional[str] = None
    entry_type: str = "article"
    raw_bibtex: str = ""

    @property
    def query_key(self) -> str:
        """用于缓存查询的规范化键。"""
        return f"{self.title.lower().strip()}|{self.year or ''}"


@dataclass
class APIResult:
    """单个 API 返回的搜索结果。"""

    source: str  # "crossref" | "dblp" | "semanticscholar" | "serpapi"
    title: str = ""
    authors: List[str] = field(default_factory=list)
    year: Optional[int] = None
    doi: Optional[str] = None
    venue: Optional[str] = None
    url: Optional[str] = None
    citation_count: Optional[int] = None
    raw_response: Dict = field(default_factory=dict)


@dataclass
class VerificationResult:
    """单条引用的验证结果。"""

    reference: RawReference
    status: str = "not_found"  # "verified" | "possible_match" | "not_found"
    match_score: float = 0.0
    best_match: Optional[APIResult] = None
    all_matches: List[Tuple[APIResult, float]] = field(default_factory=list)
    discrepancies: List[str] = field(default_factory=list)


@dataclass
class VerificationReport:
    """完整的验证报告。"""

    results: List[VerificationResult] = field(default_factory=list)
    input_file: str = ""
    timestamp: str = ""

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def verified_count(self) -> int:
        return sum(1 for r in self.results if r.status == "verified")

    @property
    def possible_count(self) -> int:
        return sum(1 for r in self.results if r.status == "possible_match")

    @property
    def not_found_count(self) -> int:
        return sum(1 for r in self.results if r.status == "not_found")

    @property
    def summary(self) -> Dict:
        return {
            "total": self.total,
            "verified": self.verified_count,
            "possible_match": self.possible_count,
            "not_found": self.not_found_count,
            "verified_pct": round(self.verified_count / self.total * 100, 1) if self.total else 0,
        }
