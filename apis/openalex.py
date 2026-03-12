"""OpenAlex API 客户端。

最强免费学术论文 API，覆盖 250M+ 学术作品，全学科。

支持:
- 标题搜索: GET /works?search=...
- DOI 查询: GET /works?filter=doi:...
- Polite Pool: 通过 mailto 参数获得 100 req/s（默认 10 req/s）

API 文档: https://docs.openalex.org/
"""

from __future__ import annotations

import re
from typing import List, Optional

from bibcheck.apis.base import BaseAPIClient
from bibcheck.models import APIResult


class OpenAlexClient(BaseAPIClient):
    """OpenAlex 学术文献搜索。"""

    name = "openalex"
    BASE_URL = "https://api.openalex.org/works"

    def __init__(self, rate_limit: float = 10.0, mailto: Optional[str] = None, **kwargs):
        super().__init__(rate_limit=rate_limit, **kwargs)
        self._mailto = mailto
        if mailto:
            self._session.headers["User-Agent"] = (
                f"BibCheck/0.1 (https://github.com/bibcheck; mailto:{mailto})"
            )

    def search(
        self,
        title: str,
        authors: Optional[List[str]] = None,
        year: Optional[int] = None,
    ) -> List[APIResult]:
        params = {
            "search": title,
            "per_page": 5,
            "select": "id,doi,display_name,authorships,publication_year,primary_location,cited_by_count,type",
        }
        if self._mailto:
            params["mailto"] = self._mailto

        data = self._get(self.BASE_URL, params=params)
        if "error" in data or "results" not in data:
            return []

        return [self._parse_item(item) for item in data["results"]]

    def lookup_by_doi(self, doi: str) -> Optional[APIResult]:
        """通过 DOI 查询（精确匹配）。"""
        params = {
            "filter": f"doi:{doi}",
            "per_page": 1,
            "select": "id,doi,display_name,authorships,publication_year,primary_location,cited_by_count,type",
        }
        if self._mailto:
            params["mailto"] = self._mailto

        data = self._get(self.BASE_URL, params=params)
        if "error" in data or "results" not in data:
            return None

        results = data["results"]
        if not results:
            return None

        return self._parse_item(results[0])

    @staticmethod
    def _strip_doi_url(doi_url: Optional[str]) -> Optional[str]:
        """去除 OpenAlex DOI 的 URL 前缀（https://doi.org/）。"""
        if not doi_url:
            return None
        return re.sub(r"^https?://doi\.org/", "", doi_url)

    @staticmethod
    def _parse_item(item: dict) -> APIResult:
        """解析 OpenAlex 返回的单条记录。"""
        title = item.get("display_name", "")

        authors = []
        for authorship in item.get("authorships", []):
            author_info = authorship.get("author", {})
            name = author_info.get("display_name")
            if name:
                authors.append(name)

        year = item.get("publication_year")

        doi = OpenAlexClient._strip_doi_url(item.get("doi"))

        venue = ""
        primary_loc = item.get("primary_location") or {}
        source = primary_loc.get("source") or {}
        venue = source.get("display_name", "")

        url = item.get("id", "")  # OpenAlex ID URL

        return APIResult(
            source="openalex",
            title=title,
            authors=authors,
            year=year,
            doi=doi,
            venue=venue,
            url=url,
            citation_count=item.get("cited_by_count"),
            raw_response=item,
        )
