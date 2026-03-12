"""DBLP API 客户端。

API 文档: https://dblp.org/faq/How+to+use+the+dblp+search+API.html
"""

from __future__ import annotations

import re
from typing import List, Optional

from bibcheck.apis.base import BaseAPIClient
from bibcheck.models import APIResult


class DBLPClient(BaseAPIClient):
    """DBLP 计算机科学文献搜索。"""

    name = "dblp"
    BASE_URL = "https://dblp.org/search/publ/api"

    def __init__(self, rate_limit: float = 1.0, **kwargs):
        super().__init__(rate_limit=rate_limit, **kwargs)

    def search(
        self,
        title: str,
        authors: Optional[List[str]] = None,
        year: Optional[int] = None,
    ) -> List[APIResult]:
        params = {
            "q": title,
            "format": "json",
            "h": 5,  # 返回条数
        }

        data = self._get(self.BASE_URL, params=params)
        if "error" in data:
            return []

        hits = data.get("result", {}).get("hits", {}).get("hit", [])
        if not hits:
            return []

        results = []
        for hit in hits:
            info = hit.get("info", {})

            # 提取标题
            item_title = info.get("title", "")
            # DBLP 标题可能以句号结尾
            item_title = item_title.rstrip(".")

            # 提取作者
            item_authors = []
            authors_data = info.get("authors", {}).get("author", [])
            if isinstance(authors_data, dict):
                authors_data = [authors_data]
            for author in authors_data:
                if isinstance(author, dict):
                    item_authors.append(author.get("text", ""))
                elif isinstance(author, str):
                    item_authors.append(author)

            # 提取年份
            item_year = None
            if info.get("year"):
                try:
                    item_year = int(info["year"])
                except (ValueError, TypeError):
                    pass

            # 提取 DOI
            doi = None
            if info.get("doi"):
                doi = info["doi"]
                # DBLP 的 doi 可能包含前缀
                if doi and not doi.startswith("10."):
                    doi_match = re.search(r"(10\.\d{4,}/\S+)", doi)
                    if doi_match:
                        doi = doi_match.group(1)

            # 提取期刊/会议
            venue = info.get("venue", "")

            results.append(APIResult(
                source=self.name,
                title=item_title,
                authors=item_authors,
                year=item_year,
                doi=doi,
                venue=venue,
                url=info.get("url", ""),
                raw_response=info,
            ))

        return results
