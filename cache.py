"""SQLite 持久化缓存，避免重复 API 请求。

改进点:
- 缓存空结果（避免对已知无结果的引用重复请求）
- 线程安全（多线程并发读写）
- 缓存统计信息
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import List, Optional

from bibcheck.models import APIResult


class SQLiteCache:
    """基于 SQLite 的查询缓存（线程安全）。"""

    def __init__(self, db_path: str, ttl_days: int = 30):
        self.db_path = db_path
        self.ttl_seconds = ttl_days * 86400
        self._lock = threading.Lock()

        # 统计
        self.hits = 0
        self.misses = 0

        # 确保目录存在
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")  # WAL 模式提升并发性能
        self._create_table()

    def _create_table(self):
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS query_cache (
                api_name TEXT NOT NULL,
                query_hash TEXT NOT NULL,
                response_json TEXT NOT NULL,
                is_empty INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                PRIMARY KEY (api_name, query_hash)
            )
        """)
        self._conn.commit()

    @staticmethod
    def _hash_query(query: str) -> str:
        return hashlib.sha256(query.encode("utf-8")).hexdigest()

    def get(self, api_name: str, query_key: str) -> Optional[List[APIResult]]:
        """查询缓存。返回结果列表，或 None 表示未命中。

        注意: 返回空列表 [] 表示命中了缓存但该查询确实无结果。
        """
        query_hash = self._hash_query(query_key)
        with self._lock:
            row = self._conn.execute(
                "SELECT response_json, created_at, is_empty FROM query_cache "
                "WHERE api_name = ? AND query_hash = ?",
                (api_name, query_hash),
            ).fetchone()

        if row is None:
            self.misses += 1
            return None

        response_json, created_at, is_empty = row
        if time.time() - created_at > self.ttl_seconds:
            # 过期，删除
            with self._lock:
                self._conn.execute(
                    "DELETE FROM query_cache WHERE api_name = ? AND query_hash = ?",
                    (api_name, query_hash),
                )
                self._conn.commit()
            self.misses += 1
            return None

        self.hits += 1

        # 空结果也是有效缓存
        if is_empty:
            return []

        try:
            data = json.loads(response_json)
            return [APIResult(**item) for item in data]
        except (json.JSONDecodeError, TypeError):
            return None

    def put(self, api_name: str, query_key: str, results: List[APIResult]):
        """写入缓存。仅缓存成功结果，空结果不缓存（允许后续重试）。"""
        if not results:
            return

        query_hash = self._hash_query(query_key)
        is_empty = 0

        data = [
            {
                "source": r.source,
                "title": r.title,
                "authors": r.authors,
                "year": r.year,
                "doi": r.doi,
                "venue": r.venue,
                "url": r.url,
                "citation_count": r.citation_count,
            }
            for r in results
        ]
        with self._lock:
            self._conn.execute(
                """INSERT OR REPLACE INTO query_cache
                   (api_name, query_hash, response_json, is_empty, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (api_name, query_hash, json.dumps(data, ensure_ascii=False), is_empty, time.time()),
            )
            self._conn.commit()

    @property
    def stats(self) -> dict:
        """缓存命中统计。"""
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total * 100, 1) if total else 0,
        }

    def size(self) -> int:
        """缓存条目总数。"""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM query_cache").fetchone()
            return row[0] if row else 0

    def clear(self):
        """清空缓存。"""
        with self._lock:
            self._conn.execute("DELETE FROM query_cache")
            self._conn.commit()

    def clear_expired(self) -> int:
        """清理过期条目，返回删除数量。"""
        cutoff = time.time() - self.ttl_seconds
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM query_cache WHERE created_at < ?", (cutoff,)
            )
            self._conn.commit()
            return cursor.rowcount

    def close(self):
        self._conn.close()
