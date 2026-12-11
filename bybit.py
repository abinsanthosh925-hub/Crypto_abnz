"""Bybit v5: spot, linear (USDT/USDC perps + USDT dated futures) and inverse. Public endpoints only."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from ..config import Settings
from ..http import HttpClient, UpstreamError
from ..models import candle_end_ms, fnum, inum, make_instrument, metric, now_ms, unavailable
from .base import Connector, UnsupportedError, make_ticker, safe

CATEGORY = {"spot": "spot", "linear_perp": "linear", "linear_delivery": "linear",
            "inverse_perp": "inverse", "inverse_delivery": "inverse"}
CTYPE = {"LinearPerpetual": "linear_perp", "LinearFutures": "linear_delivery",
         "InversePerpetual": "inverse_perp", "InverseFutures": "inverse_delivery"}
STATUS = {"Trading": "trading", "PreLaunch": "pre_trading", "Settling": "settling",
          "Delivering": "delivering", "Closed": "closed"}
KLINE = {"1m": "1", "3m": "3", "5m": "5", "15m": "15", "30m": "30", "1h": "60", "2h": "120",
         "4h": "240", "1d": "D", "1w": "W", "1M": "M"}
THROTTLE_CODES = {10006, 10018}


def _throttled(body) -> bool:
    return isinstance(body, dict) and body.get("retCode") in THROTTLE_CODES


def _yymmdd(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%y%m%d")


class BybitConnector(Connector):
    name = "bybit"
    market_types = ("spot", "linear_perp", "linear_delivery", "inverse_perp", "inverse_delivery")

    def __init__(self, settings: Settings):
        super().__init__()
        self.http = HttpClient("bybit", rps=settings.bybit_rps, timeout=settings.http_timeout_s,
                               max_retries=settings.max_retries, backoff_base=settings.backoff_base_s,
                               backoff_max=settings.backoff_max_s, throttle_check=_throttled)
        self.base = settings.bybit_url

    def clients(self):
        return [self.http]

    def source(self, mt: str) -> str:
        return "bybit:" + CATEGORY.get(mt, mt)

    async def _get(self, path: str, params: dict) -> dict:
        body = await self.http.get_json(self.base + path, params)
        if body.get("retCode") != 0:
            raise UpstreamError("bybit", f"retCode {body.get('retCode')}: {body.get('retMsg')}")
        return body["result"]

    async def _instruments_raw(self, category: str) -> list[dict]:
        async def load():
            out, cursor = [], None
            for _ in range(20):
                p = {"category": category, "limit": 1000}
                if cursor:
                    p["cursor"] = cursor
                r = await self._get("/v5/market/instruments-info", p)
                out.extend(r.get("list", []))
                cursor = r.get("nextPageCursor")
                if not cursor:
                    break
            return out
        return await self.memo("ii:" + category, 60, load)

    async def instruments(self, mt: str) -> list[dict]:
        if mt not in self.market_types:
            raise UnsupportedError(f"bybit has no {mt}")
        rows = await self._instruments_raw(CATEGORY[mt])
        out = []
        for s in rows:
            if mt == "spot":
                lot = s.get("lotSizeFilter", {})
                out.append(make_instrument(
                    exchange="bybit", market_type="spot", symbol=s["symbol"],
                    unified_symbol=s["baseCoin"] + s["quoteCoin"], base=s["baseCoin"], quote=s["quoteCoin"],
                    status=STATUS.get(s.get("status"), "unknown"), raw_status=s.get("status", ""),
                    tick_size=fnum(s.get("priceFilter", {}).get("tickSize")),
                    lot_size=fnum(lot.get("basePrecision")), min_qty=fnum(lot.get("minOrderQty")),
                    reasons={"listing_time": "Bybit spot instruments-info has no launch time; detected by snapshot diff",
                             "max_leverage": "not applicable to spot", "contract_size": "not applicable to spot",
                             "settle": "not applicable to spot"}))
                continue
            if CTYPE.get(s.get("contractType")) != mt:
                continue
            linear = mt.startswith("linear")
            dt = inum(s.get("deliveryTime")) or None
            lot = s.get("lotSizeFilter", {})
            fi = inum(s.get("fundingInterval"))
            out.append(make_instrument(
                exchange="bybit", market_type=mt, symbol=s["symbol"],
                unified_symbol=s["baseCoin"] + s["quoteCoin"] + ("" if mt.endswith("perp") or not dt else "_" + _yymmdd(dt)),
                base=s["baseCoin"], quote=s["quoteCoin"], settle=s.get("settleCoin"),
                status=STATUS.get(s.get("status"), "unknown"), raw_status=s.get("status", ""),
                listing_time=inum(s.get("launchTime")) or None, expiry_time=dt if mt.endswith("delivery") else None,
                contract_size=1.0, contract_size_unit=s["baseCoin"] if linear else "USD",
                tick_size=fnum(s.get("priceFilter", {}).get("tickSize")),
                lot_size=fnum(lot.get("qtyStep")), min_qty=fnum(lot.get("minOrderQty")),
                max_leverage=fnum(s.get("leverageFilter", {}).get("maxLeverage")),
                funding_interval_hours=(fi / 60 if fi and mt.endswith("perp") else None),
                raw_contract_type=s.get("contractType")))
        return out

    async def tickers(self, mt: str, inst_by_symbol: dict[str, dict]) -> list[dict]:
        r = await self._get("/v5/market/tickers", {"category": CATEGORY[mt]})
        out = []
        for t in r.get("list", []):
            if t["symbol"] not in inst_by_symbol:
                continue
            pct = fnum(t.get("price24hPcnt"))
            inverse = mt.startswith("inverse")
            out.append(make_ticker("bybit", mt, t["symbol"], last=t.get("lastPrice"),
                                   change_pct=pct * 100 if pct is not None else None,
                                   high=t.get("highPrice24h"), low=t.get("lowPrice24h"),
                                   # inverse: volume24h is USD contracts, turnover24h is base coin
                                   volume=t.get("turnover24h") if inverse else t.get("volume24h"),
                                   quote_volume=t.get("volume24h") if inverse else t.get("turnover24h"),
                                   ts=r.get("time") if isinstance(r, dict) else None))
        return out

    async def klines(self, inst: dict, interval: str, limit: int) -> list[dict]:
        self.check_interval(interval)
        mt = inst["market_type"]
        r = await self._get("/v5/market/kline", {"category": CATEGORY[mt], "symbol": inst["symbol"],
                                                 "interval": KLINE[interval], "limit": min(limit, 1000)})
        now = now_ms()
        inverse = mt.startswith("inverse")
        out = []
        for k in reversed(r.get("list", [])):  # Bybit returns newest first
            t = int(k[0])
            out.append({"t": t, "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4]),
                        "v": float(k[6] if inverse else k[5]), "closed": candle_end_ms(t, interval) <= now})
        return out

    async def futures(self, inst: dict, include_ratios: bool) -> dict[str, dict]:
        mt = inst["market_type"]
        if mt == "spot":
            raise UnsupportedError("spot instruments have no futures metrics")
        cat, src, sym = CATEGORY[mt], self.source(mt), inst["symbol"]
        perp = mt.endswith("perp")
        tasks = {"tk": safe(self._get("/v5/market/tickers", {"category": cat, "symbol": sym}))}
        if include_ratios:
            tasks["ls"] = safe(self._get("/v5/market/account-ratio", {"category": cat, "symbol": sym, "period": "5min", "limit": 1}))
        res = dict(zip(tasks, await asyncio.gather(*tasks.values())))
        m: dict[str, dict] = {}
        tk, err = res["tk"]
        t = (tk or {}).get("list", [None])[0] if tk else None
        if t:
            ts = inum(tk.get("time")) if isinstance(tk, dict) else None
            mark = fnum(t.get("markPrice"))
            m["mark_price"] = metric(mark, src, ts=ts)
            m["index_price"] = metric(fnum(t.get("indexPrice")), src, ts=ts)
            if perp:
                m["funding_rate"] = metric(fnum(t.get("fundingRate")), src, ts=ts, unit="fraction per funding interval")
                m["next_funding_time"] = metric(inum(t.get("nextFundingTime")) or None, src)
                m["funding_interval_hours"] = metric(inst.get("funding_interval_hours"), src, unit="hours")
            else:
                for k in ("funding_rate", "next_funding_time", "funding_interval_hours"):
                    m[k] = unavailable("delivery futures do not pay funding", src)
            oi = fnum(t.get("openInterest"))
            oiv = fnum(t.get("openInterestValue"))
            if mt.startswith("linear"):
                m["open_interest"] = metric(oi, src, unit=inst["base"], ts=ts)
                m["open_interest_value"] = metric(oiv, src, unit=inst["quote"], ts=ts)
            else:  # inverse: openInterest is USD contracts, openInterestValue is in coin
                m["open_interest"] = metric(oiv, src, unit=inst["base"], ts=ts)
                m["open_interest_value"] = metric(oi, src, unit="USD", ts=ts)
        else:
            for k in ("mark_price", "index_price", "funding_rate", "next_funding_time", "funding_interval_hours",
                      "open_interest", "open_interest_value"):
                m[k] = unavailable(err or "ticker not found", src)
        m["top_trader_long_short_ratio"] = unavailable("Bybit's public v5 API has no top-trader positioning endpoint", src)
        for k in ("taker_buy_volume", "taker_sell_volume", "taker_buy_sell_ratio"):
            m[k] = unavailable("Bybit's public v5 REST API has no aggregated taker buy/sell volume endpoint "
                               "(derivable only from the public trade stream; not implemented in Phase 2)", src)
        if include_ratios:
            ls, err = res["ls"]
            r0 = (ls or {}).get("list", [None])[0] if ls else None
            if r0 and fnum(r0.get("sellRatio")):
                b, s = fnum(r0["buyRatio"]), fnum(r0["sellRatio"])
                m["long_short_account_ratio"] = metric(b / s, src, ts=inum(r0.get("timestamp")),
                                                       note=f"accounts, 5m; long {b} / short {s}")
            else:
                m["long_short_account_ratio"] = unavailable(err or "no data for this contract", src)
        else:
            m["long_short_account_ratio"] = unavailable("not requested (include_ratios=false)", src)
        return m

    async def orderbook(self, inst: dict, depth: int) -> dict:
        mt = inst["market_type"]
        cap = 200 if mt == "spot" else 500
        r = await self._get("/v5/market/orderbook", {"category": CATEGORY[mt], "symbol": inst["symbol"], "limit": min(depth, cap)})
        bids = [[float(p), float(q)] for p, q in r.get("b", [])[:depth]]
        asks = [[float(p), float(q)] for p, q in r.get("a", [])[:depth]]
        if mt.startswith("inverse"):  # qty in USD contracts
            bids = [[p, q / p] for p, q in bids]
            asks = [[p, q / p] for p, q in asks]
        return {"bids": bids, "asks": asks, "ts": inum(r.get("ts"))}
