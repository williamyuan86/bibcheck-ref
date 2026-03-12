"""OpenCitations API 客户端。

开放引用数据，仅支持 DOI 查询（不支持标题搜索）。
主要在 DOI 预查询阶段发挥作用。

支持:
- DOI 元数据查询: GET /metadata/doi:{doi}

API 文档: https://opencitations.net/index/api/v2
"""

from __future__ import annotations

import re
from typing import List, Optional

from bibcheck.apis.base import BaseAPIClient
from bibcheck.models import APIResult


class OpenCitationsClient(BaseAPIClient):
    """OpenCitations 开放引用数据查询（仅 DOI）。"""

    name = "opencitations"
    BASE_URL = "https://opencitations.net/index/api/v2"

    def __init__(self, rate_limit: float = 10.0, **kwargs):
        super().__init__(rate_limit=rate_limit, **kwargs)

    def search(
        self,
        title: str,
        authors: Optional[List[str]] = None,
        year: Optional[int] = None,
    ) -> List[APIResult]:
        # OpenCitations 不支持标题搜索，仅支持 DOI 查询
        return []

    def lookup_by_doi(self, doi: str) -> Optional[APIResult]:
        """通过 DOI 查询元数据。"""
        url = f"{self.BASE_URL}/metadata/doi:{doi}"
        data = self._get(url)

        if isinstance(data, dict) and "error" in data:
            return None

        # OpenCitations 返回 JSON 数组
        if isinstance(data, list) and len(data) > 0:
            return self._parse_item(data[0])

        return None

    @staticmethod
    def _parse_item(item: dict) -> APIResult:
        """解析 OpenCitations 返回的单条记录。"""
        title = item.get("title", "")

        # 作者格式: "Last, First; Last, First"
        authors = []
        author_str = item.get("author", "")
        if author_str:
            for part in author_str.split(";"):
                name = part.strip()
                if name:
                    authors.append(name)

        # 年份
        year = None
        year_str = item.get("year", "")
        if year_str:
            match = re.match(r"(\d{4})", str(year_str))
            if match:
                year = int(match.group(1))

        doi = item.get("doi", "")

        venue = item.get("source_title", "")

        citation_count = None
        if item.get("citation_count"):
            try:
                citation_count = int(item["citation_count"])
            except (ValueError, TypeError):
                pass

        return APIResult(
            source="opencitations",
            title=title,
            authors=authors,
            year=year,
            doi=doi,
            venue=venue,
            url=f"https://doi.org/{doi}" if doi else "",
            citation_count=citation_count,
            raw_response=item,
        )
