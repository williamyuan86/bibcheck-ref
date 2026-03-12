"""CrossRef API 客户端。

支持:
- 标题搜索: GET /works?query.bibliographic=...
- DOI 直查: GET /works/{doi}
- Polite Pool: 通过 mailto 参数获得更稳定的服务

API 文档: https://api.crossref.org/swagger-ui/index.html
"""

from __future__ import annotations

from typing import List, Optional

from bibcheck.apis.base import BaseAPIClient
from bibcheck.models import APIResult


class CrossRefClient(BaseAPIClient):
    """CrossRef 学术文献搜索。"""

    name = "crossref"
    BASE_URL = "https://api.crossref.org/works"

    def __init__(self, rate_limit: float = 5.0, mailto: Optional[str] = None, **kwargs):
        super().__init__(rate_limit=rate_limit, **kwargs)
        self._mailto = mailto
        # CrossRef 的 polite pool 通过 mailto 激活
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
        # 同时用 query.title（精确标题匹配）和 query.bibliographic（宽泛匹配）
        # query.title 对期刊论文、统计学论文等非 CS 文献效果更好
        params = {
            "query.title": title,
            "rows": 5,
            "select": "DOI,title,author,published-print,published-online,container-title,URL",
        }
        if self._mailto:
            params["mailto"] = self._mailto

        data = self._get(self.BASE_URL, params=params)
        if "error" in data or "message" not in data:
            return []

        results = [self._parse_item(item) for item in data["message"].get("items", [])]

        # 如果 query.title 没结果，fallback 到 query.bibliographic
        if not results:
            params.pop("query.title")
            params["query.bibliographic"] = title
            data = self._get(self.BASE_URL, params=params)
            if "error" not in data and "message" in data:
                results = [self._parse_item(item) for item in data["message"].get("items", [])]

        return results

    def lookup_by_doi(self, doi: str) -> Optional[APIResult]:
        """通过 DOI 直接查询（精确匹配，最快最可靠）。"""
        data = self._get(f"{self.BASE_URL}/{doi}")
        if "error" in data or "message" not in data:
            return None
        return self._parse_item(data["message"])

    @staticmethod
    def _parse_item(item: dict) -> APIResult:
        """解析 CrossRef 返回的单条记录。"""
        # 标题
        item_title = ""
        if item.get("title"):
            item_title = item["title"][0] if isinstance(item["title"], list) else item["title"]

        # 作者
        item_authors = []
        for author in item.get("author", []):
            name_parts = []
            if author.get("given"):
                name_parts.append(author["given"])
            if author.get("family"):
                name_parts.append(author["family"])
            if name_parts:
                item_authors.append(" ".join(name_parts))

        # 年份
        item_year = None
        for date_field in ("published-print", "published-online"):
            if item.get(date_field, {}).get("date-parts"):
                parts = item[date_field]["date-parts"][0]
                if parts and parts[0]:
                    item_year = parts[0]
                    break

        # 期刊/会议
        venue = ""
        if item.get("container-title"):
            venue = (
                item["container-title"][0]
                if isinstance(item["container-title"], list)
                else item["container-title"]
            )

        return APIResult(
            source="crossref",
            title=item_title,
            authors=item_authors,
            year=item_year,
            doi=item.get("DOI"),
            venue=venue,
            url=item.get("URL"),
            raw_response=item,
        )
