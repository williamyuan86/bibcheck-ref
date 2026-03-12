"""Google Scholar via SerpAPI 客户端 (可选)。

需要 SERPAPI_KEY 环境变量。免费账户每月 100 次查询。
API 文档: https://serpapi.com/google-scholar-api
"""

from __future__ import annotations

from typing import List, Optional

from bibcheck.apis.base import BaseAPIClient
from bibcheck.models import APIResult


class SerpAPIScholarClient(BaseAPIClient):
    """通过 SerpAPI 查询 Google Scholar。"""

    name = "serpapi"
    BASE_URL = "https://serpapi.com/search.json"

    def __init__(self, api_key: str, rate_limit: float = 1.0, **kwargs):
        super().__init__(rate_limit=rate_limit, **kwargs)
        self._api_key = api_key

    def search(
        self,
        title: str,
        authors: Optional[List[str]] = None,
        year: Optional[int] = None,
    ) -> List[APIResult]:
        if not self._api_key:
            return []

        query = f'"{title}"'
        if year:
            query += f" {year}"

        params = {
            "engine": "google_scholar",
            "q": query,
            "api_key": self._api_key,
            "num": 5,
        }

        data = self._get(self.BASE_URL, params=params)
        if "error" in data or "organic_results" not in data:
            return []

        results = []
        for item in data.get("organic_results", []):
            # 提取作者
            item_authors = []
            pub_info = item.get("publication_info", {})
            if pub_info.get("authors"):
                for author in pub_info["authors"]:
                    name = author.get("name", "")
                    if name:
                        item_authors.append(name)

            # 提取年份
            item_year = None
            summary = pub_info.get("summary", "")
            import re
            year_match = re.search(r"\b((?:19|20)\d{2})\b", summary)
            if year_match:
                item_year = int(year_match.group(1))

            results.append(APIResult(
                source=self.name,
                title=item.get("title", ""),
                authors=item_authors,
                year=item_year,
                url=item.get("link", ""),
                citation_count=item.get("inline_links", {}).get("cited_by", {}).get("total"),
                raw_response=item,
            ))

        return results
