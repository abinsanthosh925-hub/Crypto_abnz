"""TTL cache: in-memory by default, Redis when REDIS_URL is set (falls back to memory if unreachable)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Optional, Protocol

log = logging.getLogger("cryptomind.cache")


class Cache(Protocol):
    backend: str

    async def get(self, key: str) -> Optional[tuple[Any, float]]:
        """Return (value, stored_at_epoch_s) or None."""

    async def set(self, key: str, value: Any, ttl: float) -> None: ...

    async def close(self) -> None: ...


class MemoryCache:
    backend = "memory"

    def __init__(self, max_entries: int = 5000):
        self._d: dict[str, tuple[float, float, Any]] = {}
        self.max_entries = max_entries

    async def get(self, key: str) -> Optional[tuple[Any, float]]:
        e = self._d.get(key)
        if not e:
            return None
        exp, stored, val = e
        if time.time() >= exp:
            self._d.pop(key, None)
            return None
        return val, stored

    async def set(self, key: str, value: Any, ttl: float) -> None:
        if len(self._d) >= self.max_entries:
            now = time.time()
            for k in [k for k, (exp, _, _) in self._d.items() if exp <= now]:
                self._d.pop(k, None)
            if len(self._d) >= self.max_entries:  # evict oldest
                for k in sorted(self._d, key=lambda k: self._d[k][1])[: self.max_entries // 10]:
                    self._d.pop(k, None)
        self._d[key] = (time.time() + ttl, time.time(), value)

    async def close(self) -> None:
        self._d.clear()


class RedisCache:
    backend = "redis"

    def __init__(self, url: str, prefix: str = "cryptomind:"):
        import redis.asyncio as aioredis  # imported lazily: optional dependency

        self.r = aioredis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
        self.prefix = prefix

    async def ping(self) -> None:
        await self.r.ping()

    async def get(self, key: str) -> Optional[tuple[Any, float]]:
        raw = await self.r.get(self.prefix + key)
        if raw is None:
            return None
        obj = json.loads(raw)
        return obj["v"], obj["ts"]

    async def set(self, key: str, value: Any, ttl: float) -> None:
        await self.r.set(self.prefix + key, json.dumps({"v": value, "ts": time.time()}), ex=max(1, int(ttl)))

    async def close(self) -> None:
        await self.r.aclose()


async def make_cache(redis_url: Optional[str]) -> Cache:
    if redis_url:
        try:
            c = RedisCache(redis_url)
            await c.ping()
            log.info("cache backend: redis")
            return c
        except Exception as e:  # noqa: BLE001
            log.error("redis unavailable, falling back to in-memory cache", extra={"error": str(e)[:200]})
    return MemoryCache()


class SingleFlight:
    """Per-key locks so concurrent requests for the same key hit the upstream once."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    def lock(self, key: str) -> asyncio.Lock:
        lk = self._locks.get(key)
        if lk is None:
            lk = self._locks[key] = asyncio.Lock()
        if len(self._locks) > 10000:
            for k in [k for k, v in self._locks.items() if not v.locked()][:5000]:
                self._locks.pop(k, None)
        return lk
