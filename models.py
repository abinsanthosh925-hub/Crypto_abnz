"""Normalized data models shared by all connectors."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

MarketType = Literal["spot", "linear_perp", "inverse_perp", "linear_delivery", "inverse_delivery"]
MARKET_TYPES: tuple[str, ...] = ("spot", "linear_perp", "inverse_perp", "linear_delivery", "inverse_delivery")
DERIVATIVES = MARKET_TYPES[1:]
Freshness = Literal["real-time", "delayed", "historical", "unavailable"]
INTERVALS: tuple[str, ...] = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d", "1w", "1M")
STATUSES = ("trading", "pre_trading", "halted", "settling", "delivering", "closed", "unknown")


def now_ms() -> int:
    return int(time.time() * 1000)


def iso(ms: Optional[float] = None) -> Optional[str]:
    if ms is None:
        ms = time.time() * 1000
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def fnum(x: Any) -> Optional[float]:
    """Parse an exchange number. Empty strings / None stay None (never 0)."""
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def inum(x: Any) -> Optional[int]:
    v = fnum(x)
    return int(v) if v is not None else None


class Instrument(BaseModel):
    exchange: str
    market_type: MarketType
    symbol: str = Field(description="exchange-native symbol / instId")
    unified_symbol: str = Field(description="BASEQUOTE, plus _YYMMDD for delivery contracts")
    base: str
    quote: str
    settle: Optional[str] = None
    status: str = Field(description="normalized: " + ", ".join(STATUSES))
    raw_status: str
    listing_time: Optional[int] = None
    listing_time_iso: Optional[str] = None
    expiry_time: Optional[int] = None
    contract_size: Optional[float] = None
    contract_size_unit: Optional[str] = None
    tick_size: Optional[float] = None
    lot_size: Optional[float] = None
    min_qty: Optional[float] = None
    max_leverage: Optional[float] = None
    funding_interval_hours: Optional[float] = None
    raw_contract_type: Optional[str] = None
    unavailable: dict[str, str] = Field(default_factory=dict, description="field -> reason it is null")


def make_instrument(**kw: Any) -> dict:
    """Build a normalized instrument dict; any null field without a reason gets a generic one."""
    reasons: dict[str, str] = kw.pop("reasons", {}) or {}
    inst = Instrument(**kw)
    if inst.listing_time is not None:
        inst.listing_time_iso = iso(inst.listing_time)
    for fld in ("listing_time", "contract_size", "tick_size", "lot_size", "min_qty", "max_leverage", "settle"):
        if getattr(inst, fld) is None:
            inst.unavailable[fld] = reasons.get(fld, f"{inst.exchange} does not provide {fld} for {inst.market_type}")
    if inst.market_type in DERIVATIVES and inst.funding_interval_hours is None and inst.market_type.endswith("perp"):
        inst.unavailable["funding_interval_hours"] = reasons.get("funding_interval_hours", "not in instrument metadata; see /api/futures")
    return inst.model_dump()


def metric(value: Any, source: str, *, unit: str | None = None, ts: int | None = None,
           reason: str | None = None, note: str | None = None) -> dict:
    """A single metric. Missing values are null + status 'unavailable' + reason, never 0."""
    if value is None:
        return {"value": None, "status": "unavailable", "reason": reason or "not provided by source", "source": source}
    out: dict[str, Any] = {"value": value, "status": "ok", "source": source}
    if unit:
        out["unit"] = unit
    if ts is not None:
        out["ts"] = ts
        out["ts_iso"] = iso(ts)
    if note:
        out["note"] = note
    return out


def unavailable(reason: str, source: str) -> dict:
    return metric(None, source, reason=reason)


INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "1d": 86_400_000, "1w": 604_800_000,
}


def candle_end_ms(t: int, interval: str) -> int:
    if interval == "1M":
        d = datetime.fromtimestamp(t / 1000, timezone.utc)
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        return int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp() * 1000)
    return t + INTERVAL_MS[interval]
