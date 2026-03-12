"""arXiv API 客户端。

专门用于预印本论文检索（CS、物理、数学等）。

支持:
- 标题搜索: GET /api/query?search_query=ti:...
- 返回 Atom XML 格式

API 文档: https://info.arxiv.org/help/api/
注意: arXiv 建议每 3 秒不超过 1 次请求。
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from typing import List, Optional
from urllib.parse import quote

from bibcheck.apis.base import BaseAPIClient
from bibcheck.models import APIResult

logger = logging.getLogger("bibcheck")

# Atom / arXiv 命名空间
_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}


class ArXivClient(BaseAPIClient):
    """arXiv 预印本搜索。"""

    name = "arxiv"
    BASE_URL = "http://export.arxiv.org/api/query"

    def __init__(self, rate_limit: float = 0.33, **kwargs):
        super().__init__(rate_limit=rate_limit, **kwargs)

    def search(
        self,
        title: str,
        authors: Optional[List[str]] = None,
        year: Optional[int] = None,
    ) -> List[APIResult]:
        # 构建搜索查询
        query = f"ti:{quote(title)}"
        if authors:
            # 取第一作者的姓氏缩小范围
            first_author = authors[0]
            last_name = first_author.split()[-1] if first_author else ""
            if last_name:
                query += f"+AND+au:{quote(last_name)}"

        params = {
            "search_query": query,
            "max_results": 5,
            "sortBy": "relevance",
            "sortOrder": "descending",
        }

        resp = self._request_raw("GET", self.BASE_URL, params=params)
        if resp is None:
            return []

        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as e:
            logger.warning(f"[arxiv] XML parse error: {e}")
            return []

        results = []
        for entry in root.findall("atom:entry", _NS):
            parsed = self._parse_entry(entry)
            if parsed:
                results.append(parsed)

        return results

    @staticmethod
    def _parse_entry(entry: ET.Element) -> Optional[APIResult]:
        """解析 Atom XML 中的单条 entry。"""
        # 标题（可能含换行）
        title_el = entry.find("atom:title", _NS)
        title = " ".join((title_el.text or "").split()) if title_el is not None else ""
        if not title:
            return None

        # 作者
        authors = []
        for author_el in entry.findall("atom:author", _NS):
            name_el = author_el.find("atom:name", _NS)
            if name_el is not None and name_el.text:
                authors.append(name_el.text.strip())

        # 发布日期 → 年份
        published_el = entry.find("atom:published", _NS)
        year = None
        if published_el is not None and published_el.text:
            match = re.match(r"(\d{4})", published_el.text)
            if match:
                year = int(match.group(1))

        # URL (arXiv abs 链接)
        url = ""
        id_el = entry.find("atom:id", _NS)
        if id_el is not None and id_el.text:
            url = id_el.text.strip()

        # DOI（如果有）
        doi = None
        doi_el = entry.find("arxiv:doi", _NS)
        if doi_el is not None and doi_el.text:
            doi = doi_el.text.strip()

        return APIResult(
            source="arxiv",
            title=title,
            authors=authors,
            year=year,
            doi=doi,
            venue="arXiv",
            url=url,
            raw_response={},
        )
