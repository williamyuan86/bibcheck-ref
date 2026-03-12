"""核心验证编排器。

查询策略（按优先级）:
1. DOI 直查 — 有 DOI 的引用，先通过 CrossRef/Semantic Scholar DOI 接口精确查询
2. Semantic Scholar 批量 — 收集有 DOI 的引用，用 POST /paper/batch 一次查完
3. 逐条搜索 — 没有 DOI 或 DOI 查询失败的，逐条搜索各 API

这样大幅减少 API 请求数，260 条引用中有 DOI 的可能一次批量请求就搞定。
"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

from bibcheck.cache import SQLiteCache
from bibcheck.config import BibCheckConfig
from bibcheck.matching import find_best_match
from bibcheck.models import (
    APIResult,
    RawReference,
    VerificationReport,
    VerificationResult,
)

logger = logging.getLogger("bibcheck")

# CS 相关的期刊/会议关键词，用于判断是否为 CS 文献
_CS_VENUE_KEYWORDS = {
    "neurips", "nips", "icml", "iclr", "aaai", "ijcai", "cvpr", "iccv", "eccv",
    "acl", "emnlp", "naacl", "sigir", "kdd", "www", "vldb", "sigmod", "icde",
    "fse", "icse", "issta", "uai", "aistats", "colt",
    "neural information processing", "machine learning", "artificial intelligence",
    "computer vision", "natural language", "data mining",
    "arxiv", "corr", "preprint",
    "ieee trans", "acm trans", "jmlr", "tpami", "tmlr",
}


def _get_cascade_priority(ref: RawReference) -> Dict[str, int]:
    """根据引用特征动态决定 API 查询优先级。

    有 DOI → OpenAlex 优先（覆盖广、速度快）
    arXiv/预印本 → arXiv API 优先
    CS/ML/AI 文献 → DBLP 优先（CS 覆盖最好）
    其他文献 → OpenAlex 优先（全学科 250M+ 覆盖）
    """
    venue = (ref.journal or ref.booktitle or "").lower()
    title_lower = ref.title.lower()

    is_cs = any(kw in venue or kw in title_lower for kw in _CS_VENUE_KEYWORDS)
    is_preprint = any(kw in venue or kw in title_lower for kw in ("arxiv", "preprint", "corr"))

    if ref.doi:
        # 有 DOI → OpenAlex 最快最广，CrossRef 权威，OpenCitations DOI 专用
        return {
            "openalex": 0, "crossref": 1, "opencitations": 2,
            "semanticscholar": 3, "dblp": 4, "arxiv": 5, "serpapi": 6,
        }
    elif is_preprint:
        # arXiv/预印本 → arXiv API 优先
        return {
            "arxiv": 0, "semanticscholar": 1, "openalex": 2,
            "dblp": 3, "crossref": 4, "serpapi": 5, "opencitations": 6,
        }
    elif is_cs:
        # CS 文献 → DBLP 优先
        return {
            "dblp": 0, "openalex": 1, "semanticscholar": 2,
            "arxiv": 3, "crossref": 4, "serpapi": 5, "opencitations": 6,
        }
    else:
        # 非 CS 文献 → OpenAlex 优先（全学科覆盖）
        return {
            "openalex": 0, "crossref": 1, "semanticscholar": 2,
            "dblp": 3, "arxiv": 4, "serpapi": 5, "opencitations": 6,
        }


def _create_api_clients(config: BibCheckConfig) -> Dict[str, object]:
    """根据配置创建 API 客户端字典。"""
    from bibcheck.apis.crossref import CrossRefClient
    from bibcheck.apis.dblp import DBLPClient
    from bibcheck.apis.semantic_scholar import SemanticScholarClient
    from bibcheck.apis.openalex import OpenAlexClient
    from bibcheck.apis.arxiv import ArXivClient
    from bibcheck.apis.opencitations import OpenCitationsClient

    clients = {}
    api_factories = {
        "crossref": lambda: CrossRefClient(
            rate_limit=config.rate_limits.get("crossref", 5.0),
            mailto=config.crossref_mailto,
        ),
        "dblp": lambda: DBLPClient(
            rate_limit=config.rate_limits.get("dblp", 1.0),
        ),
        "semanticscholar": lambda: SemanticScholarClient(
            rate_limit=config.rate_limits.get("semanticscholar", 3.0),
        ),
        "openalex": lambda: OpenAlexClient(
            rate_limit=config.rate_limits.get("openalex", 10.0),
            mailto=config.openalex_mailto or config.crossref_mailto,
        ),
        "arxiv": lambda: ArXivClient(
            rate_limit=config.rate_limits.get("arxiv", 0.33),
        ),
        "opencitations": lambda: OpenCitationsClient(
            rate_limit=config.rate_limits.get("opencitations", 10.0),
        ),
    }

    for api_name in config.apis:
        if api_name in api_factories:
            clients[api_name] = api_factories[api_name]()
        elif api_name == "serpapi" and config.serpapi_key:
            from bibcheck.apis.serpapi_scholar import SerpAPIScholarClient
            clients["serpapi"] = SerpAPIScholarClient(
                api_key=config.serpapi_key,
                rate_limit=config.rate_limits.get("serpapi", 1.0),
            )

    return clients


def parse_input_file(file_path: str) -> List[RawReference]:
    """根据文件扩展名自动选择解析器。"""
    ext = Path(file_path).suffix.lower()

    if ext == ".bib":
        from bibcheck.parsers.bibtex_parser import parse_bibtex_file
        return parse_bibtex_file(file_path)
    elif ext == ".pdf":
        from bibcheck.parsers.pdf_parser import parse_pdf_file
        return parse_pdf_file(file_path)
    else:
        raise ValueError(f"Unsupported file type: {ext}. Supported: .bib, .pdf")


def _search_single_api(client, ref: RawReference, cache: Optional[SQLiteCache]) -> List[APIResult]:
    """查询单个 API（带缓存）。"""
    cache_key = f"{client.name}:{ref.query_key}"
    if cache:
        cached = cache.get(client.name, ref.query_key)
        if cached is not None:
            return cached

    try:
        results = client.search(ref.title, ref.authors, ref.year)
    except Exception as e:
        logger.warning(f"[{client.name}] search failed for '{ref.cite_key}': {e}")
        results = []

    if cache:
        cache.put(client.name, ref.query_key, results)

    return results


class BibVerifier:
    """参考文献验证器。"""

    def __init__(self, config: Optional[BibCheckConfig] = None):
        self.config = config or BibCheckConfig.load()
        self._clients = _create_api_clients(self.config)

        self._cache = None
        if self.config.cache_enabled:
            self._cache = SQLiteCache(
                self.config.cache_path,
                ttl_days=self.config.cache_ttl_days,
            )

    def verify_file(
        self,
        file_path: str,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> VerificationReport:
        """验证文件中的所有引用。"""
        references = parse_input_file(file_path)
        total = len(references)

        # Phase 1: DOI 批量预查询（减少后续逐条请求）
        doi_prefetch = self._batch_doi_prefetch(references)

        # Phase 2: 逐条验证（对无 DOI 或预查询失败的引用）
        results = []
        for idx, ref in enumerate(references):
            if progress_callback:
                progress_callback(idx, total, ref.cite_key)

            prefetched = doi_prefetch.get(ref.cite_key, [])
            vr = self._verify_single(ref, prefetched_results=prefetched)
            results.append(vr)

        if progress_callback:
            progress_callback(total, total, "done")

        report = VerificationReport(
            results=results,
            input_file=os.path.abspath(file_path),
            timestamp=datetime.now().isoformat(),
        )

        # 输出统计
        if self._cache:
            stats = self._cache.stats
            logger.info(
                f"Cache stats: {stats['hits']} hits, {stats['misses']} misses, "
                f"{stats['hit_rate']}% hit rate"
            )
        for client in self._clients.values():
            s = client.stats
            logger.info(f"API [{s['name']}]: {s['requests']} requests, {s['errors']} errors")

        return report

    def _batch_doi_prefetch(self, references: List[RawReference]) -> Dict[str, List[APIResult]]:
        """批量 DOI 预查询：利用 Semantic Scholar batch API 一次查询所有有 DOI 的引用。

        Returns:
            {cite_key: [APIResult, ...]} 映射
        """
        result_map: Dict[str, List[APIResult]] = {}

        # 收集有 DOI 的引用
        doi_refs = [(ref, ref.doi) for ref in references if ref.doi]
        if not doi_refs:
            return result_map

        logger.info(f"Batch DOI prefetch: {len(doi_refs)} references with DOI")

        # Semantic Scholar 批量查询
        ss_client = self._clients.get("semanticscholar")
        if ss_client and hasattr(ss_client, "batch_lookup"):
            paper_ids = [f"DOI:{doi}" for _, doi in doi_refs]

            # 先检查缓存
            uncached_indices = []
            uncached_ids = []
            for i, (ref, doi) in enumerate(doi_refs):
                if self._cache:
                    cached = self._cache.get("semanticscholar_doi", doi)
                    if cached is not None:
                        result_map[ref.cite_key] = cached
                        continue
                uncached_indices.append(i)
                uncached_ids.append(paper_ids[i])

            # 批量查询未缓存的
            if uncached_ids:
                try:
                    batch_results = ss_client.batch_lookup(uncached_ids)
                    for idx, api_result in zip(uncached_indices, batch_results):
                        ref, doi = doi_refs[idx]
                        if api_result:
                            result_map[ref.cite_key] = [api_result]
                            if self._cache:
                                self._cache.put("semanticscholar_doi", doi, [api_result])
                except Exception as e:
                    logger.warning(f"Batch DOI lookup failed: {e}")

        # CrossRef DOI 直查（并行）
        cr_client = self._clients.get("crossref")
        if cr_client and hasattr(cr_client, "lookup_by_doi"):
            # 只查 Semantic Scholar 没查到的
            remaining = [(ref, doi) for ref, doi in doi_refs if ref.cite_key not in result_map]
            if remaining:
                with ThreadPoolExecutor(max_workers=self.config.concurrency) as executor:
                    futures = {}
                    for ref, doi in remaining:
                        # 检查缓存
                        if self._cache:
                            cached = self._cache.get("crossref_doi", doi)
                            if cached is not None:
                                result_map.setdefault(ref.cite_key, []).extend(cached)
                                continue
                        futures[executor.submit(cr_client.lookup_by_doi, doi)] = (ref, doi)

                    for future in as_completed(futures):
                        ref, doi = futures[future]
                        try:
                            api_result = future.result()
                            if api_result:
                                result_map.setdefault(ref.cite_key, []).append(api_result)
                                if self._cache:
                                    self._cache.put("crossref_doi", doi, [api_result])
                        except Exception:
                            pass

        # OpenAlex DOI 查询（仅查前面未解决的）
        oa_client = self._clients.get("openalex")
        if oa_client and hasattr(oa_client, "lookup_by_doi"):
            remaining = [(ref, doi) for ref, doi in doi_refs if ref.cite_key not in result_map]
            if remaining:
                with ThreadPoolExecutor(max_workers=self.config.concurrency) as executor:
                    futures = {}
                    for ref, doi in remaining:
                        if self._cache:
                            cached = self._cache.get("openalex_doi", doi)
                            if cached is not None:
                                result_map.setdefault(ref.cite_key, []).extend(cached)
                                continue
                        futures[executor.submit(oa_client.lookup_by_doi, doi)] = (ref, doi)

                    for future in as_completed(futures):
                        ref, doi = futures[future]
                        try:
                            api_result = future.result()
                            if api_result:
                                result_map.setdefault(ref.cite_key, []).append(api_result)
                                if self._cache:
                                    self._cache.put("openalex_doi", doi, [api_result])
                        except Exception:
                            pass

        # OpenCitations DOI 查询（仅查前面未解决的）
        oc_client = self._clients.get("opencitations")
        if oc_client and hasattr(oc_client, "lookup_by_doi"):
            remaining = [(ref, doi) for ref, doi in doi_refs if ref.cite_key not in result_map]
            if remaining:
                with ThreadPoolExecutor(max_workers=self.config.concurrency) as executor:
                    futures = {}
                    for ref, doi in remaining:
                        if self._cache:
                            cached = self._cache.get("opencitations_doi", doi)
                            if cached is not None:
                                result_map.setdefault(ref.cite_key, []).extend(cached)
                                continue
                        futures[executor.submit(oc_client.lookup_by_doi, doi)] = (ref, doi)

                    for future in as_completed(futures):
                        ref, doi = futures[future]
                        try:
                            api_result = future.result()
                            if api_result:
                                result_map.setdefault(ref.cite_key, []).append(api_result)
                                if self._cache:
                                    self._cache.put("opencitations_doi", doi, [api_result])
                        except Exception:
                            pass

        logger.info(f"DOI prefetch resolved: {len(result_map)}/{len(doi_refs)} references")
        return result_map

    def _verify_single(
        self,
        ref: RawReference,
        prefetched_results: Optional[List[APIResult]] = None,
    ) -> VerificationResult:
        """验证单条引用。"""
        all_api_results: List[APIResult] = list(prefetched_results or [])

        # 如果 DOI 预查询已经有高置信度结果，跳过逐条搜索
        if all_api_results:
            _, best_score, _, _ = find_best_match(ref, all_api_results)
            if best_score >= self.config.verified_threshold:
                # 已经确认，不需要再查
                best_match, best_score, discrepancies, all_matches = find_best_match(
                    ref, all_api_results
                )
                return VerificationResult(
                    reference=ref,
                    status="verified",
                    match_score=best_score,
                    best_match=best_match,
                    all_matches=all_matches,
                    discrepancies=discrepancies,
                )

        # 查询策略
        clients_list = list(self._clients.values())

        if self.config.search_strategy == "cascade":
            # Cascade: 按优先级逐个 API 查询，命中 (score >= threshold) 即停
            # 根据引用特征动态调整优先级:
            # - 有 DOI 的 → CrossRef 优先（DOI 是 CrossRef 的核心能力）
            # - arXiv/CS 会议/期刊 → DBLP 优先
            # - 其他（统计学、生物学等非 CS 文献）→ CrossRef 优先
            priority = _get_cascade_priority(ref)
            sorted_clients = sorted(
                clients_list, key=lambda c: priority.get(c.name, 99)
            )

            for client in sorted_clients:
                # 跳过熔断中的 API
                if client.is_circuit_open:
                    continue

                results = _search_single_api(client, ref, self._cache)
                all_api_results.extend(results)

                # 检查是否已有足够好的匹配
                if results:
                    _, score, _, _ = find_best_match(ref, all_api_results)
                    if score >= self.config.verified_threshold:
                        break  # 已验证，不需要继续查
        else:
            # Parallel: 同时查所有 API
            with ThreadPoolExecutor(
                max_workers=min(self.config.concurrency, len(clients_list))
            ) as executor:
                futures = {
                    executor.submit(_search_single_api, client, ref, self._cache): client.name
                    for client in clients_list
                    if not client.is_circuit_open
                }
                for future in as_completed(futures):
                    try:
                        results = future.result()
                        all_api_results.extend(results)
                    except Exception:
                        pass

        # 匹配评分
        best_match, best_score, discrepancies, all_matches = find_best_match(ref, all_api_results)

        # 分类
        if best_score >= self.config.verified_threshold:
            status = "verified"
        elif best_score >= self.config.possible_threshold:
            status = "possible_match"
        else:
            status = "not_found"

        return VerificationResult(
            reference=ref,
            status=status,
            match_score=best_score,
            best_match=best_match,
            all_matches=all_matches,
            discrepancies=discrepancies,
        )

    def close(self):
        if self._cache:
            self._cache.close()
