"""Connector interface. One connector per exchange covers all of its market types."""
from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Optional

from ..http import HttpClient, UpstreamError
from ..models import INTERVALS, fnum


class UnsupportedError(Exception):
    """Request is valid but the exchange / market type does not support it."""


def make_ticker(exchange: str, market_type: str, symbol: str, *, last, change_pct, high, low,
                volume, quote_volume, ts=None, estimated: Optional[dict[str, str]] = None,
                reasons: Optional[dict[str, str]] = None) -> dict:
    t = {
        "exchange": exchange, "market_type": market_type, "symbol": symbol,
        "last": fnum(last), "change_pct": fnum(change_pct), "high": fnum(high), "low": fnum(low),
        "volume": fnum(volume), "quote_volume": fnum(quote_volume),
        "ts": int(ts) if ts not in (None, "") else None,
        "unavailable": {}, "estimated": estimated or {},
    }
    for k in ("last", "change_pct", "high", "low", "volume", "quote_volume"):
        if t[k] is None:
            t["unavailable"][k] = (reasons or {}).get(k, f"{exchange} did not return {k}")
    return t


class Connector(ABC):
    name: str = ""
    market_types: tuple[str, ...] = ()

    def __init__(self) -> None:
        self._memo: dict[str, tuple[float, Any]] = {}
        self._memo_locks: dict[str, asyncio.Lock] = {}

    async def memo(self, key: str, ttl: float, fn: Callable[[], Awaitable[Any]]) -> Any:
        """Small per-connector memo for raw payloads shared by several market types."""
        lk = self._memo_locks.setdefault(key, asyncio.Lock())
        async with lk:
            hit = self._memo.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
            val = await fn()
            self._memo[key] = (time.time(), val)
            return val

    @abstractmethod
    def source(self, market_type: str) -> str: ...

    @abstractmethod
    def clients(self) -> list[HttpClient]: ...

    @abstractmethod
    async def instruments(self, market_type: str) -> list[dict]: ...

    @abstractmethod
    async def tickers(self, market_type: str, inst_by_symbol: dict[str, dict]) -> list[dict]: ...

    @abstractmethod
    async def klines(self, inst: dict, interval: str, limit: int) -> list[dict]: ...

    @abstractmethod
    async def futures(self, inst: dict, include_ratios: bool) -> dict[str, dict]: ...

    @abstractmethod
    async def orderbook(self, inst: dict, depth: int) -> dict: ...

    @staticmethod
    def check_interval(interval: str) -> None:
        if interval not in INTERVALS:
            raise UnsupportedError(f"interval must be one of {', '.join(INTERVALS)}")


async def safe(coro: Awaitable[Any]) -> tuple[Any, Optional[str]]:
    """Run one sub-request; return (result, None) or (None, reason)."""
    try:
        return await coro, None
    except UpstreamError as e:
        return None, f"upstream error: {e.message}"[:300]
    except (KeyError, IndexError, TypeError, ValueError) as e:
        return None, f"unexpected payload: {type(e).__name__}: {e}"[:300]
