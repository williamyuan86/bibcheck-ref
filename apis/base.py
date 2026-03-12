"""API 客户端抽象基类。

改进点:
- 指数退避重试（自动处理 HTTP 429 / 5xx）
- 解析 Retry-After header
- 请求失败计数与熔断
"""

from __future__ import annotations

import logging
import time
import threading
from abc import ABC, abstractmethod
from typing import List, Optional

import requests

from bibcheck.models import APIResult

logger = logging.getLogger("bibcheck")


class RateLimiter:
    """令牌桶速率限制器（线程安全）。"""

    def __init__(self, rate: float):
        """rate: 每秒允许的请求数。"""
        self._min_interval = 1.0 / rate if rate > 0 else 0
        self._last_call = 0.0
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            now = time.time()
            elapsed = now - self._last_call
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_call = time.time()


class BaseAPIClient(ABC):
    """API 客户端抽象基类，含速率限制、指数退避重试和熔断机制。"""

    name: str = "base"

    def __init__(
        self,
        rate_limit: float = 1.0,
        timeout: int = 15,
        max_retries: int = 2,
        base_backoff: float = 2.0,
    ):
        self._limiter = RateLimiter(rate_limit)
        self._timeout = timeout
        self._max_retries = max_retries
        self._base_backoff = base_backoff
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "BibCheck/0.1 (Academic Reference Verification Tool; mailto:bibcheck@example.com)"
        })

        # 请求统计
        self.request_count = 0
        self.error_count = 0

        # 熔断器: 连续 429 次数过多时暂时禁用
        self._consecutive_429 = 0
        self._circuit_open_until = 0.0  # 熔断恢复时间戳
        self._circuit_open_count = 0
        self._lock = threading.Lock()

    @abstractmethod
    def search(
        self,
        title: str,
        authors: Optional[List[str]] = None,
        year: Optional[int] = None,
    ) -> List[APIResult]:
        """搜索学术数据库，返回匹配结果。"""
        ...

    def _get(self, url: str, params: dict = None) -> dict:
        """带速率限制和指数退避重试的 GET 请求。"""
        return self._request("GET", url, params=params)

    def _post(self, url: str, json_data: dict = None, params: dict = None) -> dict:
        """带速率限制和指数退避重试的 POST 请求。"""
        return self._request("POST", url, params=params, json_data=json_data)

    @property
    def is_circuit_open(self) -> bool:
        """熔断器是否打开（API 暂时不可用）。"""
        if self._circuit_open_until <= 0:
            return False
        if time.time() >= self._circuit_open_until:
            # 熔断期结束，半开状态允许重试
            with self._lock:
                self._circuit_open_until = 0
                self._consecutive_429 = 0
            return False
        return True

    def _trip_circuit(self):
        """触发熔断，暂停该 API 一段时间。"""
        with self._lock:
            self._circuit_open_count += 1
            # 熔断时间递增: 60s, 120s, 300s
            cooldown = min(60 * (2 ** (self._circuit_open_count - 1)), 300)
            self._circuit_open_until = time.time() + cooldown
            logger.warning(
                f"[{self.name}] Circuit breaker OPEN — pausing for {cooldown}s "
                f"(trip #{self._circuit_open_count})"
            )

    def _request(
        self,
        method: str,
        url: str,
        params: dict = None,
        json_data: dict = None,
    ) -> dict:
        """通用请求方法，含重试逻辑和熔断机制。"""
        # 熔断器检查
        if self.is_circuit_open:
            return {"error": f"[{self.name}] circuit breaker open, skipping"}

        last_error = None

        for attempt in range(self._max_retries + 1):
            self._limiter.wait()
            self.request_count += 1

            try:
                if method == "GET":
                    resp = self._session.get(url, params=params, timeout=self._timeout)
                else:
                    resp = self._session.post(
                        url, params=params, json=json_data, timeout=self._timeout
                    )

                # 成功 — 重置 429 计数
                if resp.status_code == 200:
                    with self._lock:
                        self._consecutive_429 = 0
                    return resp.json()

                # 429 Too Many Requests
                if resp.status_code == 429:
                    with self._lock:
                        self._consecutive_429 += 1

                    # 连续 3 次 429 → 触发熔断
                    if self._consecutive_429 >= 3:
                        self._trip_circuit()
                        return {"error": f"[{self.name}] rate limited, circuit breaker tripped"}

                    retry_after = self._parse_retry_after(resp)
                    wait_time = retry_after or (self._base_backoff * (2 ** attempt))
                    logger.info(
                        f"[{self.name}] 429, waiting {wait_time:.0f}s "
                        f"(attempt {attempt + 1}/{self._max_retries + 1})"
                    )
                    time.sleep(wait_time)
                    continue

                # 5xx 服务器错误 — 重试
                if resp.status_code >= 500:
                    wait_time = self._base_backoff * (2 ** attempt)
                    time.sleep(wait_time)
                    continue

                # 其他 4xx — 不重试
                self.error_count += 1
                return {"error": f"HTTP {resp.status_code}"}

            except requests.exceptions.Timeout:
                last_error = "timeout"
                time.sleep(self._base_backoff * (2 ** attempt))
                continue

            except requests.exceptions.ConnectionError:
                last_error = "connection error"
                time.sleep(self._base_backoff * (2 ** attempt))
                continue

            except (requests.RequestException, ValueError) as e:
                self.error_count += 1
                return {"error": str(e)}

        self.error_count += 1
        return {"error": f"Max retries: {last_error}"}

    def _request_raw(
        self,
        method: str,
        url: str,
        params: dict = None,
    ) -> Optional[requests.Response]:
        """通用请求方法，返回原始 Response 对象（不解析 JSON）。

        用于 arXiv 等返回 XML 格式的 API。
        复用与 _request 相同的速率限制、重试和熔断逻辑。
        """
        if self.is_circuit_open:
            return None

        last_error = None

        for attempt in range(self._max_retries + 1):
            self._limiter.wait()
            self.request_count += 1

            try:
                if method == "GET":
                    resp = self._session.get(url, params=params, timeout=self._timeout)
                else:
                    resp = self._session.post(url, params=params, timeout=self._timeout)

                if resp.status_code == 200:
                    with self._lock:
                        self._consecutive_429 = 0
                    return resp

                if resp.status_code == 429:
                    with self._lock:
                        self._consecutive_429 += 1
                    if self._consecutive_429 >= 3:
                        self._trip_circuit()
                        return None
                    retry_after = self._parse_retry_after(resp)
                    wait_time = retry_after or (self._base_backoff * (2 ** attempt))
                    logger.info(
                        f"[{self.name}] 429, waiting {wait_time:.0f}s "
                        f"(attempt {attempt + 1}/{self._max_retries + 1})"
                    )
                    time.sleep(wait_time)
                    continue

                if resp.status_code >= 500:
                    time.sleep(self._base_backoff * (2 ** attempt))
                    continue

                self.error_count += 1
                return None

            except requests.exceptions.Timeout:
                last_error = "timeout"
                time.sleep(self._base_backoff * (2 ** attempt))
                continue
            except requests.exceptions.ConnectionError:
                last_error = "connection error"
                time.sleep(self._base_backoff * (2 ** attempt))
                continue
            except requests.RequestException:
                self.error_count += 1
                return None

        self.error_count += 1
        return None

    @staticmethod
    def _parse_retry_after(resp: requests.Response) -> Optional[float]:
        """解析 Retry-After header（秒数或日期）。"""
        retry_after = resp.headers.get("Retry-After")
        if retry_after is None:
            return None
        try:
            return float(retry_after)
        except ValueError:
            # 可能是 HTTP 日期格式，保守等待 10 秒
            return 10.0

    @property
    def stats(self) -> dict:
        return {
            "name": self.name,
            "requests": self.request_count,
            "errors": self.error_count,
        }
