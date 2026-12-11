"""Persistence interface for instrument snapshots and newly-detected listings.

Phase 2 ships a JSON-file implementation. A PostgreSQL implementation (planned with the
OHLCV / signal-history / paper-trade tables in a later phase) only has to implement
``SnapshotStore`` and be returned from ``make_store``.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Optional, Protocol


class SnapshotStore(Protocol):
    async def load_snapshot(self, exchange: str, market_type: str) -> Optional[dict]: ...

    async def save_snapshot(self, exchange: str, market_type: str, symbols: list[str], taken_at: int) -> None: ...

    async def record_new(self, exchange: str, market_type: str, items: list[dict]) -> None: ...

    async def recent_new(self, since_ms: int) -> list[dict]: ...


class FileSnapshotStore:
    def __init__(self, directory: str):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    def _p(self, name: str) -> Path:
        return self.dir / name

    def _write(self, path: Path, obj) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(obj))
        os.replace(tmp, path)

    async def load_snapshot(self, exchange: str, market_type: str) -> Optional[dict]:
        p = self._p(f"snapshot_{exchange}_{market_type}.json")
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return None

    async def save_snapshot(self, exchange: str, market_type: str, symbols: list[str], taken_at: int) -> None:
        async with self._lock:
            self._write(self._p(f"snapshot_{exchange}_{market_type}.json"),
                        {"exchange": exchange, "market_type": market_type, "taken_at": taken_at, "symbols": sorted(symbols)})

    async def record_new(self, exchange: str, market_type: str, items: list[dict]) -> None:
        if not items:
            return
        async with self._lock:
            p = self._p("new_listings.json")
            cur = json.loads(p.read_text()) if p.exists() else []
            cur.extend(items)
            self._write(p, cur[-5000:])

    async def recent_new(self, since_ms: int) -> list[dict]:
        p = self._p("new_listings.json")
        if not p.exists():
            return []
        return [x for x in json.loads(p.read_text()) if x.get("detected_at", 0) >= since_ms]


def make_store(snapshot_dir: str) -> SnapshotStore:
    # Later: if DATABASE_URL is set, return PostgresSnapshotStore(DATABASE_URL)
    return FileSnapshotStore(snapshot_dir)
