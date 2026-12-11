"""HTTP client with per-provider token-bucket rate limiting, timeouts and backoff.

* 429 (Too Many Requests): honour Retry-After, otherwise exponential backoff with jitter,
  up to ``max_retries``; then the provider is paused for the retry window and a
  ``RateLimitedError`` is raised.
* 418 (Binance IP ban): never retried. The provider is paused for Retry-After seconds
  (min 60 s) and every call fails fast until then, so we don't extend the ban.
* 5xx / timeouts / connection errors: retried with backoff.
* Provider-level throttling reported inside a 200 body (Bybit retCode 10006, OKX 50011)
  is detected through ``throttle_check`` and handled like a 429.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Callable, Optional

import httpx

log = logging.getLogger("cryptomind.http")


class UpstreamError(Exception):
    def __init__(self, source: str, message: str, status_code: int | None = None):
        super().__init__(f"{source}: {message}")
        self.source, self.message, self.status_code = source, message, status_code


class RateLimitedError(UpstreamError):
    def __init__(self, source: str, retry_after: float, message: str = "rate limited"):
        super().__init__(source, f"{message}; retry after {retry_after:.1f}s", 429)
        self.retry_after = retry_after


class TokenBucket:
    def __init__(self, rate: float, burst: Optional[int] = None):
        self.rate = max(rate, 0.01)
        self.capacity = float(burst or max(1, int(rate)))
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                await asyncio.sleep((1 - self.tokens) / self.rate)


def _retry_after(resp: httpx.Response) -> Optional[float]:
    v = resp.headers.get("Retry-After")
    if v is None:
        return None
    try:
        return max(0.0, float(v))
    except ValueError:
        return None


class HttpClient:
    def __init__(self, source: str, *, rps: float, timeout: float = 10.0, max_retries: int = 3,
                 backoff_base: float = 0.5, backoff_max: float = 10.0,
                 headers: Optional[dict] = None, client: Optional[httpx.AsyncClient] = None,
                 throttle_check: Optional[Callable[[Any], bool]] = None):
        self.source = source
        self.bucket = TokenBucket(rps, burst=max(1, int(rps)))
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self.throttle_check = throttle_check
        self._client = client
        self._own_client = client is None
        self._headers = {"User-Agent": "CryptoMindAI/0.2 (+market-data)", **(headers or {})}
        self.blocked_until = 0.0
        self.stats = {"requests": 0, "retries": 0, "rate_limited": 0, "errors": 0}
        self.last_weight: Optional[str] = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout, headers=self._headers,
                                             limits=httpx.Limits(max_connections=20, max_keepalive_connections=10))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._own_client:
            await self._client.aclose()
            self._client = None

    def _backoff(self, attempt: int, retry_after: Optional[float]) -> float:
        if retry_after is not None:
            return min(retry_after, self.backoff_max)
        return min(self.backoff_max, self.backoff_base * (2 ** attempt)) * (0.8 + random.random() * 0.4)

    async def get_json(self, url: str, params: Optional[dict] = None) -> Any:
        now = time.monotonic()
        if now < self.blocked_until:
            raise RateLimitedError(self.source, self.blocked_until - now, "provider paused after rate limit")
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            await self.bucket.acquire()
            self.stats["requests"] += 1
            t0 = time.monotonic()
            try:
                resp = await self.client.get(url, params=params, timeout=self.timeout)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_err = e
                self.stats["errors"] += 1
                log.warning("upstream transport error", extra={"source": self.source, "url": url, "attempt": attempt,
                                                                "error": type(e).__name__, "detail": str(e)[:200]})
                if attempt < self.max_retries:
                    self.stats["retries"] += 1
                    await asyncio.sleep(self._backoff(attempt, None))
                    continue
                raise UpstreamError(self.source, f"{type(e).__name__}: {e}") from e

            w = resp.headers.get("x-mbx-used-weight-1m") or resp.headers.get("X-MBX-USED-WEIGHT-1M")
            if w:
                self.last_weight = w
            if resp.status_code == 418:
                ra = max(_retry_after(resp) or 60.0, 60.0)
                self.blocked_until = time.monotonic() + ra
                self.stats["rate_limited"] += 1
                log.error("upstream IP ban (418); pausing provider",
                          extra={"source": self.source, "url": url, "retry_after_s": ra})
                raise RateLimitedError(self.source, ra, "IP banned by provider (HTTP 418)")

            throttled = resp.status_code == 429
            body: Any = None
            if not throttled and resp.status_code < 400:
                try:
                    body = resp.json()
                except ValueError as e:
                    raise UpstreamError(self.source, f"invalid JSON from {url}", resp.status_code) from e
                if self.throttle_check and self.throttle_check(body):
                    throttled = True
            if throttled:
                self.stats["rate_limited"] += 1
                ra = _retry_after(resp)
                log.warning("upstream rate limited", extra={"source": self.source, "url": url, "attempt": attempt,
                                                             "status": resp.status_code, "retry_after_s": ra})
                if attempt < self.max_retries:
                    self.stats["retries"] += 1
                    await asyncio.sleep(self._backoff(attempt, ra))
                    continue
                pause = ra if ra is not None else self._backoff(attempt, None)
                self.blocked_until = time.monotonic() + pause
                raise RateLimitedError(self.source, pause)

            if resp.status_code >= 500:
                last_err = UpstreamError(self.source, f"HTTP {resp.status_code}", resp.status_code)
                self.stats["errors"] += 1
                log.warning("upstream 5xx", extra={"source": self.source, "url": url, "status": resp.status_code,
                                                    "attempt": attempt})
                if attempt < self.max_retries:
                    self.stats["retries"] += 1
                    await asyncio.sleep(self._backoff(attempt, _retry_after(resp)))
                    continue
                raise last_err
            if resp.status_code >= 400:
                self.stats["errors"] += 1
                text = resp.text[:300]
                log.warning("upstream 4xx", extra={"source": self.source, "url": url, "status": resp.status_code,
                                                    "params": params, "body": text})
                raise UpstreamError(self.source, f"HTTP {resp.status_code}: {text}", resp.status_code)
            log.debug("upstream ok", extra={"source": self.source, "url": url,
                                            "ms": round((time.monotonic() - t0) * 1000)})
            return body
        raise UpstreamError(self.source, f"exhausted retries: {last_err}")  # pragma: no cover
