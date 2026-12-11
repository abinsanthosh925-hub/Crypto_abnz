"""MarketService: caching, symbol resolution, listing detection and response envelopes."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable, Optional

from .cache import Cache, SingleFlight
from .config import Settings
from .connectors import Connector, UnsupportedError
from .http import UpstreamError
from .models import metric, DERIVATIVES, INTERVAL_MS, INTERVALS, MARKET_TYPES, candle_end_ms, iso, now_ms
from .providers import GlobalMarketProvider
from .storage import SnapshotStore

log = logging.getLogger("cryptomind.service")


class NotFoundError(Exception):
    pass


class BadRequestError(Exception):
    pass


class MarketService:
    def __init__(self, settings: Settings, cache: Cache, store: SnapshotStore,
                 connectors: dict[str, Connector], global_provider: GlobalMarketProvider):
        self.s = settings
        self.cache = cache
        self.store = store
        self.connectors = connectors
        self.gp = global_provider
        self.sf = SingleFlight()
        self.snapshot_baseline: dict[str, Optional[int]] = {}

    # ---------------- helpers ----------------
    async def _cached(self, key: str, ttl: float, fn: Callable[[], Awaitable[Any]]) -> tuple[Any, float, bool]:
        hit = await self._cache_get(key)
        if hit is not None:
            return hit[0], time.time() - hit[1], True
        async with self.sf.lock(key):
            hit = await self._cache_get(key)
            if hit is not None:
                return hit[0], time.time() - hit[1], True
            val = await fn()
            try:
                await self.cache.set(key, val, ttl)
            except Exception as e:  # noqa: BLE001 - a cache outage must not break the API
                log.error("cache set failed", extra={"key": key, "error": str(e)[:200]})
            return val, 0.0, False

    async def _cache_get(self, key: str):
        try:
            return await self.cache.get(key)
        except Exception as e:  # noqa: BLE001
            log.error("cache get failed", extra={"key": key, "error": str(e)[:200]})
            return None

    def envelope(self, source: str, data: Any, *, freshness: str, age: float = 0.0, cached: bool = False, **extra) -> dict:
        if freshness == "real-time" and age > self.s.realtime_max_age_s:
            freshness = "delayed"
        return {"source": source, "fetched_at": iso(now_ms() - age * 1000), "freshness": freshness,
                "cached": cached, "cache_age_s": round(age, 2), **extra, "data": data}

    def conn(self, exchange: str) -> Connector:
        c = self.connectors.get((exchange or "").lower())
        if c is None:
            raise BadRequestError(f"exchange must be one of {', '.join(self.connectors)}")
        return c

    @staticmethod
    def check_mt(mt: str) -> str:
        if mt not in MARKET_TYPES:
            raise BadRequestError(f"market_type must be one of {', '.join(MARKET_TYPES)}")
        return mt

    def _combos(self, exchange: Optional[str], market_type: Optional[str]) -> list[tuple[str, str]]:
        exs = [self.conn(exchange).name] if exchange else list(self.connectors)
        mts = [self.check_mt(market_type)] if market_type else list(MARKET_TYPES)
        return [(e, m) for e in exs for m in mts if m in self.connectors[e].market_types]

    # ---------------- instruments ----------------
    async def instruments(self, exchange: str, mt: str) -> tuple[list[dict], float, bool]:
        c = self.conn(exchange)
        self.check_mt(mt)

        async def load():
            lst = await c.instruments(mt)
            await self._track_listings(c.name, mt, lst)
            return lst
        return await self._cached(f"inst:{c.name}:{mt}", self.s.ttl_instruments_s, load)

    async def _track_listings(self, ex: str, mt: str, lst: list[dict]) -> None:
        try:
            prev = await self.store.load_snapshot(ex, mt)
            now = now_ms()
            cur = {i["symbol"] for i in lst}
            if prev:
                self.snapshot_baseline[f"{ex}:{mt}"] = prev.get("taken_at")
                added = cur - set(prev.get("symbols", []))
                if added:
                    by = {i["symbol"]: i for i in lst}
                    await self.store.record_new(ex, mt, [
                        {"exchange": ex, "market_type": mt, "symbol": s, "unified_symbol": by[s]["unified_symbol"],
                         "detected_at": now, "previous_snapshot_at": prev.get("taken_at"),
                         "listing_time": by[s].get("listing_time")} for s in sorted(added)])
                    log.info("new instruments detected by snapshot diff",
                             extra={"exchange": ex, "market_type": mt, "count": len(added)})
            else:
                self.snapshot_baseline[f"{ex}:{mt}"] = None
            await self.store.save_snapshot(ex, mt, list(cur), now)
        except Exception as e:  # noqa: BLE001
            log.error("snapshot tracking failed", extra={"exchange": ex, "market_type": mt, "error": str(e)[:300]})

    async def _gather_instruments(self, combos):
        async def one(ex, mt):
            try:
                lst, age, cached = await self.instruments(ex, mt)
                return ex, mt, lst, age, None
            except (UpstreamError, UnsupportedError) as e:
                log.error("instrument discovery failed", extra={"exchange": ex, "market_type": mt, "error": str(e)[:300]})
                return ex, mt, [], 0.0, str(e)
        return await asyncio.gather(*(one(e, m) for e, m in combos))

    async def instruments_query(self, exchange=None, market_type=None, quote=None, status=None, base=None,
                                search=None, limit=5000, offset=0) -> dict:
        combos = self._combos(exchange, market_type)
        res = await self._gather_instruments(combos)
        items, counts, errors, ages = [], {}, [], []
        for ex, mt, lst, age, err in res:
            counts.setdefault(ex, {})[mt] = None if err else len(lst)
            if err:
                errors.append({"exchange": ex, "market_type": mt, "status": "unavailable", "reason": err})
                continue
            ages.append(age)
            items.extend(lst)
        if quote:
            q = {x.strip().upper() for x in quote.split(",")}
            items = [i for i in items if i["quote"].upper() in q]
        if base:
            b = {x.strip().upper() for x in base.split(",")}
            items = [i for i in items if i["base"].upper() in b]
        if status:
            st = {x.strip().lower() for x in status.split(",")}
            items = [i for i in items if i["status"] in st]
        if search:
            s = search.upper()
            items = [i for i in items if s in i["symbol"].upper() or s in i["unified_symbol"].upper()]
        src = ",".join(sorted({self.connectors[e].source(m) for e, m in combos}))
        fresh = "unavailable" if not ages else "real-time"
        return self.envelope(src, items[offset: offset + limit], freshness=fresh, age=max(ages or [0]),
                             cached=bool(ages) and min(ages) > 0, total=len(items), counts=counts, errors=errors)

    async def new_listings(self, days: Optional[int] = None, exchange=None, market_type=None) -> dict:
        days = days or self.s.new_listing_days
        combos = self._combos(exchange, market_type)
        res = await self._gather_instruments(combos)
        since = now_ms() - days * 86_400_000
        found: dict[tuple, dict] = {}
        errors, baseline = [], {}
        for ex, mt, lst, _, err in res:
            if err:
                errors.append({"exchange": ex, "market_type": mt, "status": "unavailable", "reason": err})
                continue
            b = self.snapshot_baseline.get(f"{ex}:{mt}")
            baseline[f"{ex}:{mt}"] = ({"previous_snapshot_at": iso(b)} if b else
                                      {"previous_snapshot_at": None,
                                       "note": "first snapshot taken now; diff-based detection starts on the next refresh"})
            for i in lst:
                methods = []
                if i.get("listing_time") and i["listing_time"] >= since:
                    methods.append("listing_time")
                if i["status"] == "pre_trading":
                    methods.append("pre_trading_status")
                if methods:
                    found[(ex, mt, i["symbol"])] = {**i, "detected_by": methods}
        wanted = set(combos)
        by_key = {(e, m): {i["symbol"]: i for i in lst} for e, m, lst, _, err in res if not err}
        for rec in await self.store.recent_new(since):
            k = (rec["exchange"], rec["market_type"])
            if k not in wanted:
                continue
            key = (*k, rec["symbol"])
            inst = by_key.get(k, {}).get(rec["symbol"])
            entry = found.get(key) or {**(inst or rec), "detected_by": []}
            entry["detected_by"] = sorted(set(entry["detected_by"]) | {"snapshot_diff"})
            entry["snapshot_detected_at"] = iso(rec["detected_at"])
            found[key] = entry
        items = sorted(found.values(), key=lambda x: x.get("listing_time") or 0, reverse=True)
        src = ",".join(sorted({self.connectors[e].source(m) for e, m in combos}))
        return self.envelope(src, items, freshness="real-time" if len(errors) < len(combos) else "unavailable",
                             total=len(items), window_days=days, snapshot_baseline=baseline, errors=errors)

    async def resolve(self, exchange: str, mt: str, symbol: str) -> dict:
        lst, _, _ = await self.instruments(exchange, mt)
        s = symbol.strip().upper()
        for i in lst:
            if i["symbol"].upper() == s:
                return i
        norm = s.replace("-", "").replace("/", "").replace("_", "")
        cands = [i for i in lst if i["unified_symbol"].upper() == s or i["unified_symbol"].upper().replace("_", "") == norm]
        if len(cands) > 1:
            live = [i for i in cands if i["status"] == "trading"]
            cands = live or cands
        if len(cands) == 1:
            return cands[0]
        if len(cands) > 1:
            raise BadRequestError(f"'{symbol}' is ambiguous on {exchange} {mt}: use one of "
                                  + ", ".join(i["symbol"] for i in cands[:10]))
        raise NotFoundError(f"no {mt} instrument '{symbol}' on {exchange} (use /api/instruments?exchange={exchange}&market_type={mt}&search=...)")

    # ---------------- tickers ----------------
    async def tickers(self, exchange=None, market_type="spot", quote=None, symbol=None, status="trading",
                      sort="quote_volume", order="desc", limit=500) -> dict:
        combos = self._combos(exchange, market_type)

        async def one(ex, mt):
            c = self.connectors[ex]
            try:
                insts, _, _ = await self.instruments(ex, mt)
                by = {i["symbol"]: i for i in insts}
                rows, age, cached = await self._cached(f"tick:{ex}:{mt}", self.s.ttl_tickers_s, lambda: c.tickers(mt, by))
                out = []
                for t in rows:
                    i = by.get(t["symbol"])
                    if i is None:
                        continue
                    out.append({**t, "unified_symbol": i["unified_symbol"], "base": i["base"], "quote": i["quote"],
                                "status": i["status"]})
                return out, age, None
            except (UpstreamError, UnsupportedError) as e:
                log.error("tickers failed", extra={"exchange": ex, "market_type": mt, "error": str(e)[:300]})
                return [], 0.0, {"exchange": ex, "market_type": mt, "status": "unavailable", "reason": str(e)}

        res = await asyncio.gather(*(one(e, m) for e, m in combos))
        items = [t for r in res for t in r[0]]
        errors = [r[2] for r in res if r[2]]
        ages = [r[1] for r in res if not r[2]]
        if quote:
            q = {x.strip().upper() for x in quote.split(",")}
            items = [t for t in items if t["quote"].upper() in q]
        if status:
            st = {x.strip().lower() for x in status.split(",")}
            items = [t for t in items if t["status"] in st]
        if symbol:
            s = symbol.upper().replace("-", "").replace("/", "")
            items = [t for t in items if t["symbol"].upper() == symbol.upper() or t["unified_symbol"].upper() == s]
        if sort:
            if sort not in ("quote_volume", "volume", "change_pct", "abs_change_pct", "last"):
                raise BadRequestError("sort must be quote_volume, volume, change_pct, abs_change_pct or last")
            key = (lambda t: abs(t["change_pct"]) if t["change_pct"] is not None else None) if sort == "abs_change_pct" else (lambda t: t[sort])
            have = [t for t in items if key(t) is not None]
            missing = [t for t in items if key(t) is None]  # metrics that are unavailable sort last, never as 0
            have.sort(key=key, reverse=(order != "asc"))
            items = have + missing
        src = ",".join(sorted({self.connectors[e].source(m) for e, m in combos}))
        return self.envelope(src, items[:limit], freshness="real-time" if ages else "unavailable",
                             age=max(ages or [0]), cached=bool(ages) and min(ages) > 0, total=len(items), errors=errors)

    # ---------------- klines ----------------
    async def klines(self, exchange: str, symbol: str, market_type: str = "spot", interval: str = "1h", limit: int = 500) -> dict:
        if interval not in INTERVALS:
            raise BadRequestError(f"interval must be one of {', '.join(INTERVALS)}")
        if not 1 <= limit <= 1500:
            raise BadRequestError("limit must be between 1 and 1500")
        c = self.conn(exchange)
        inst = await self.resolve(c.name, self.check_mt(market_type), symbol)
        key = f"kl:{c.name}:{market_type}:{inst['symbol']}:{interval}:{limit}"
        candles, age, cached = await self._cached(key, self.s.ttl_klines_s, lambda: c.klines(inst, interval, limit))
        if not candles:
            fresh = "unavailable"
        else:
            end = candle_end_ms(candles[-1]["t"], interval)
            iv = INTERVAL_MS.get(interval, 31 * 86_400_000)
            fresh = "historical" if end < now_ms() - iv else "real-time"
        return self.envelope(c.source(market_type), candles, freshness=fresh, age=age, cached=cached,
                             exchange=c.name, symbol=inst["symbol"], unified_symbol=inst["unified_symbol"],
                             market_type=market_type, interval=interval, count=len(candles),
                             candle_format="{t: open time ms UTC, o, h, l, c, v: base-asset volume, closed: bool}")

    # ---------------- futures ----------------
    async def futures(self, exchange: str, symbol: str, market_type: str = "linear_perp", include_ratios: bool = True) -> dict:
        c = self.conn(exchange)
        if self.check_mt(market_type) not in DERIVATIVES:
            raise BadRequestError("market_type must be a derivatives type: " + ", ".join(DERIVATIVES))
        inst = await self.resolve(c.name, market_type, symbol)
        key = f"fut:{c.name}:{market_type}:{inst['symbol']}:{int(include_ratios)}"
        m, age, cached = await self._cached(key, self.s.ttl_futures_s, lambda: c.futures(inst, include_ratios))
        un = [k for k, v in m.items() if v["status"] == "unavailable"]
        return self.envelope(c.source(market_type), m, freshness="real-time" if len(un) < len(m) else "unavailable",
                             age=age, cached=cached, exchange=c.name, symbol=inst["symbol"],
                             unified_symbol=inst["unified_symbol"], market_type=market_type,
                             max_leverage=metric(inst.get("max_leverage"), c.source(market_type),
                                                 reason=inst.get("unavailable", {}).get("max_leverage")),
                             unavailable_metrics=un)

    # ---------------- order book ----------------
    async def orderbook(self, exchange: str, symbol: str, market_type: str = "spot", depth: int = 50) -> dict:
        if not 1 <= depth <= 500:
            raise BadRequestError("depth must be between 1 and 500")
        c = self.conn(exchange)
        inst = await self.resolve(c.name, self.check_mt(market_type), symbol)
        key = f"ob:{c.name}:{market_type}:{inst['symbol']}:{depth}"
        ob, age, cached = await self._cached(key, self.s.ttl_orderbook_s, lambda: c.orderbook(inst, depth))
        bids, asks = ob["bids"], ob["asks"]
        stats: dict[str, Any] = {"levels_bid": len(bids), "levels_ask": len(asks)}
        if bids and asks:
            bb, ba = bids[0][0], asks[0][0]
            mid = (bb + ba) / 2
            bq, aq = sum(q for _, q in bids), sum(q for _, q in asks)
            bn, an = sum(p * q for p, q in bids), sum(p * q for p, q in asks)
            stats.update(best_bid=bb, best_ask=ba, mid=mid, spread=ba - bb, spread_bps=(ba - bb) / mid * 1e4,
                         bid_depth_base=bq, ask_depth_base=aq, bid_depth_quote=bn, ask_depth_quote=an,
                         imbalance=(bn - an) / (bn + an) if (bn + an) else None)
            stats["imbalance_note"] = "(bid notional - ask notional) / total over the returned levels; +1 = all bids"
            fresh = "real-time"
        else:
            stats["reason"] = "empty order book"
            fresh = "unavailable"
        return self.envelope(c.source(market_type), {"stats": stats, "bids": bids, "asks": asks,
                                                     "quantity_unit": inst["base"], "exchange_ts": ob.get("ts")},
                             freshness=fresh, age=age, cached=cached, exchange=c.name, symbol=inst["symbol"],
                             market_type=market_type, depth=depth)

    # ---------------- market-wide ----------------
    async def global_market(self) -> dict:
        d, age, cached = await self._cached("global", self.s.ttl_global_s, self.gp.global_market)
        d = dict(d)
        ts = d.pop("_provider_ts", None)
        return self.envelope("coingecko", d, freshness="delayed", age=age, cached=cached, provider_updated_at=iso(ts) if ts else None,
                             note="CoinGecko aggregates refresh every few minutes; treated as delayed data")

    async def fear_greed(self, limit: int = 1) -> dict:
        d, age, cached = await self._cached(f"fng:{limit}", self.s.ttl_feargreed_s, lambda: self.gp.fear_greed(limit))
        d = dict(d)
        ts = d.pop("_provider_ts", None)
        return self.envelope("alternative.me", d, freshness="delayed", age=age, cached=cached,
                             provider_updated_at=iso(ts) if ts else None, note="index is published once per day")

    def health(self) -> dict:
        clients = [cl for c in self.connectors.values() for cl in c.clients()] + self.gp.clients()
        now = time.monotonic()
        return {"cache_backend": self.cache.backend, "exchanges": list(self.connectors),
                "providers": {cl.source: {**cl.stats, "paused_for_s": round(max(0.0, cl.blocked_until - now), 1),
                                          "binance_used_weight_1m": cl.last_weight} for cl in clients}}
