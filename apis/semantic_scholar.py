"""Semantic Scholar API 客户端。

支持:
- 单条搜索: GET /paper/search
- 批量查询: POST /paper/batch (一次最多 500 篇)
- DOI 直查: GET /paper/DOI:{doi}

API 文档: https://api.semanticscholar.org/api-docs/graph
"""

from __future__ import annotations

from typing import Dict, List, Optional

from bibcheck.apis.base import BaseAPIClient
from bibcheck.models import APIResult


_FIELDS = "title,authors,year,externalIds,venue,citationCount,url"


class SemanticScholarClient(BaseAPIClient):
    """Semantic Scholar 学术搜索，arXiv 覆盖率高。"""

    name = "semanticscholar"
    BASE_URL = "https://api.semanticscholar.org/graph/v1"

    def __init__(self, rate_limit: float = 3.0, api_key: Optional[str] = None, **kwargs):
        super().__init__(rate_limit=rate_limit, **kwargs)
        if api_key:
            self._session.headers["x-api-key"] = api_key

    def search(
        self,
        title: str,
        authors: Optional[List[str]] = None,
        year: Optional[int] = None,
    ) -> List[APIResult]:
        """按标题搜索论文。"""
        params = {
            "query": title,
            "limit": 5,
            "fields": _FIELDS,
        }
        if year:
            params["year"] = str(year)

        data = self._get(f"{self.BASE_URL}/paper/search", params=params)
        if "error" in data or "data" not in data:
            return []

        return [self._parse_item(item) for item in data.get("data", [])]

    def lookup_by_doi(self, doi: str) -> Optional[APIResult]:
        """通过 DOI 直接查询论文（精确匹配，不消耗搜索配额）。"""
        data = self._get(
            f"{self.BASE_URL}/paper/DOI:{doi}",
            params={"fields": _FIELDS},
        )
        if "error" in data or "title" not in data:
            return None
        return self._parse_item(data)

    def batch_lookup(self, paper_ids: List[str]) -> List[Optional[APIResult]]:
        """批量查询论文（一次最多 500 篇）。

        paper_ids 格式:
        - DOI:     "DOI:10.1234/..."
        - arXiv:   "ArXiv:2305.00050"
        - CorpusId: "CorpusId:12345"
        """
        if not paper_ids:
            return []

        results: List[Optional[APIResult]] = []

        # 分批处理，每批最多 500
        for i in range(0, len(paper_ids), 500):
            batch = paper_ids[i:i + 500]
            data = self._post(
                f"{self.BASE_URL}/paper/batch",
                json_data={"ids": batch},
                params={"fields": _FIELDS},
            )

            if isinstance(data, dict) and "error" in data:
                results.extend([None] * len(batch))
                continue

            if isinstance(data, list):
                for item in data:
                    if item and isinstance(item, dict) and "title" in item:
                        results.append(self._parse_item(item))
                    else:
                        results.append(None)
            else:
                results.extend([None] * len(batch))

        return results

    @staticmethod
    def _parse_item(item: dict) -> APIResult:
        """解析 API 返回的单条结果。"""
        authors = []
        for author in item.get("authors", []):
            name = author.get("name", "")
            if name:
                authors.append(name)

        doi = None
        ext_ids = item.get("externalIds", {}) or {}
        if ext_ids.get("DOI"):
            doi = ext_ids["DOI"]

        url = item.get("url", "")
        if not url and ext_ids.get("CorpusId"):
            url = f"https://www.semanticscholar.org/paper/{ext_ids['CorpusId']}"

        return APIResult(
            source="semanticscholar",
            title=item.get("title", ""),
            authors=authors,
            year=item.get("year"),
            doi=doi,
            venue=item.get("venue", ""),
            url=url,
            citation_count=item.get("citationCount"),
            raw_response=item,
        )
