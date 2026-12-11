"""OKX v5: SPOT, SWAP (perpetuals) and FUTURES (dated). Public endpoints only."""
from __future__ import annotations

import asyncio
from typing import Optional

from ..config import Settings
from ..http import HttpClient, UpstreamError
from ..models import fnum, inum, make_instrument, metric, unavailable
from .base import Connector, UnsupportedError, make_ticker, safe

INST_TYPE = {"spot": "SPOT", "linear_perp": "SWAP", "inverse_perp": "SWAP",
             "linear_delivery": "FUTURES", "inverse_delivery": "FUTURES"}
STATUS = {"live": "trading", "preopen": "pre_trading", "suspend": "halted", "test": "pre_trading", "expired": "closed"}
BAR = {"1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "2h": "2H",
       "4h": "4H", "1d": "1Dutc", "1w": "1Wutc", "1M": "1Mutc"}
THROTTLE = {"50011", "50061"}


def _throttled(body) -> bool:
    return isinstance(body, dict) and str(body.get("code")) in THROTTLE


def _mt_of(s: dict) -> Optional[str]:
    t = s["instType"]
    if t == "SPOT":
        return "spot"
    kind = s.get("ctType")
    if kind not in ("linear", "inverse"):
        return None
    return f"{kind}_{'perp' if t == 'SWAP' else 'delivery'}"


class OkxConnector(Connector):
    name = "okx"
    market_types = ("spot", "linear_perp", "linear_delivery", "inverse_perp", "inverse_delivery")

    def __init__(self, settings: Settings):
        super().__init__()
        self.http = HttpClient("okx", rps=settings.okx_rps, timeout=settings.http_timeout_s,
                               max_retries=settings.max_retries, backoff_base=settings.backoff_base_s,
                               backoff_max=settings.backoff_max_s, throttle_check=_throttled)
        self.base = settings.okx_url

    def clients(self):
        return [self.http]

    def source(self, mt: str) -> str:
        return "okx:" + INST_TYPE.get(mt, mt).lower()

    async def _get(self, path: str, params: dict) -> list:
        body = await self.http.get_json(self.base + path, params)
        if str(body.get("code")) != "0":
            raise UpstreamError("okx", f"code {body.get('code')}: {body.get('msg')}")
        return body.get("data", [])

    async def instruments(self, mt: str) -> list[dict]:
        if mt not in self.market_types:
            raise UnsupportedError(f"okx has no {mt}")
        it = INST_TYPE[mt]
        rows = await self.memo("inst:" + it, 60, lambda: self._get("/api/v5/public/instruments", {"instType": it}))
        out = []
        for s in rows:
            if _mt_of(s) != mt:
                continue
            if mt == "spot":
                base, quote, settle = s["baseCcy"], s["quoteCcy"], None
            else:
                parts = (s.get("uly") or s.get("instFamily") or "").split("-")
                base, quote, settle = parts[0], (parts[1] if len(parts) > 1 else ""), s.get("settleCcy") or None
            uni = base + quote + ("_" + s["instId"].rsplit("-", 1)[-1] if mt.endswith("delivery") else "")
            fi: Optional[float] = None
            out.append(make_instrument(
                exchange="okx", market_type=mt, symbol=s["instId"], unified_symbol=uni,
                base=base, quote=quote, settle=settle,
                status=STATUS.get(s.get("state"), "unknown"), raw_status=s.get("state", ""),
                listing_time=inum(s.get("listTime")) or None,
                expiry_time=inum(s.get("expTime")) or None if mt.endswith("delivery") else None,
                contract_size=fnum(s.get("ctVal")) if mt != "spot" else None,
                contract_size_unit=s.get("ctValCcy") or None,
                tick_size=fnum(s.get("tickSz")), lot_size=fnum(s.get("lotSz")), min_qty=fnum(s.get("minSz")),
                max_leverage=fnum(s.get("lever")), funding_interval_hours=fi,
                raw_contract_type=(s.get("ruleType") or None) if mt != "spot" else None,
                reasons={"max_leverage": "OKX lists no leverage for this spot pair (not margin-enabled)" if mt == "spot" else "not provided",
                         "contract_size": "not applicable to spot", "settle": "not applicable to spot",
                         "funding_interval_hours": "OKX publishes it via /public/funding-rate; see /api/futures"}))
        return out

    async def tickers(self, mt: str, inst_by_symbol: dict[str, dict]) -> list[dict]:
        rows = await self._get("/api/v5/market/tickers", {"instType": INST_TYPE[mt]})
        out = []
        for t in rows:
            inst = inst_by_symbol.get(t["instId"])
            if inst is None:
                continue
            last, op = fnum(t.get("last")), fnum(t.get("open24h"))
            chg = (last / op - 1) * 100 if (last is not None and op) else None
            est: dict[str, str] = {}
            if mt == "spot":
                vol, qv = fnum(t.get("vol24h")), fnum(t.get("volCcy24h"))
            else:
                vol = fnum(t.get("volCcy24h"))  # base currency for derivatives
                if mt.startswith("inverse"):
                    cs, n = inst.get("contract_size"), fnum(t.get("vol24h"))
                    qv = n * cs if (n is not None and cs) else None
                else:
                    qv = vol * last if (vol is not None and last is not None) else None
                    est["quote_volume"] = "base volume x last price (OKX does not return quote volume for linear derivatives)"
            out.append(make_ticker("okx", mt, t["instId"], last=last, change_pct=chg, high=t.get("high24h"),
                                   low=t.get("low24h"), volume=vol, quote_volume=qv, ts=t.get("ts"), estimated=est))
        return out

    async def klines(self, inst: dict, interval: str, limit: int) -> list[dict]:
        self.check_interval(interval)
        bar, iid = BAR[interval], inst["instId"] if "instId" in inst else inst["symbol"]
        rows = await self._get("/api/v5/market/candles", {"instId": iid, "bar": bar, "limit": min(limit, 300)})
        # page further back with history-candles (100 per call) when more is requested
        while len(rows) < limit and rows:
            older = await self._get("/api/v5/market/history-candles",
                                    {"instId": iid, "bar": bar, "after": rows[-1][0], "limit": min(100, limit - len(rows))})
            if not older:
                break
            rows.extend(older)
        spot = inst["market_type"] == "spot"
        out = []
        seen = set()
        for k in reversed(rows):  # newest first -> oldest first
            t = int(k[0])
            if t in seen:
                continue
            seen.add(t)
            out.append({"t": t, "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4]),
                        "v": float(k[5] if spot else k[6]), "closed": k[8] == "1"})
        return out[-limit:]

    async def futures(self, inst: dict, include_ratios: bool) -> dict[str, dict]:
        mt = inst["market_type"]
        if mt == "spot":
            raise UnsupportedError("spot instruments have no futures metrics")
        it, src, iid = INST_TYPE[mt], self.source(mt), inst["symbol"]
        perp = mt.endswith("perp")
        idx = f"{inst['base']}-{inst['quote']}"
        tasks = {
            "mark": safe(self._get("/api/v5/public/mark-price", {"instType": it, "instId": iid})),
            "idx": safe(self._get("/api/v5/market/index-tickers", {"instId": idx})),
            "oi": safe(self._get("/api/v5/public/open-interest", {"instType": it, "instId": iid})),
        }
        if perp:
            tasks["fr"] = safe(self._get("/api/v5/public/funding-rate", {"instId": iid}))
        if include_ratios:
            p = {"instId": iid, "period": "5m", "limit": 1}
            tasks["ls"] = safe(self._get("/api/v5/rubik/stat/contracts/long-short-account-ratio-contract", p))
            tasks["top"] = safe(self._get("/api/v5/rubik/stat/contracts/long-short-position-ratio-contract-top-trader", p))
            tasks["taker"] = safe(self._get("/api/v5/rubik/stat/taker-volume-contract", {**p, "unit": "2"}))
        res = dict(zip(tasks, await asyncio.gather(*tasks.values())))
        m: dict[str, dict] = {}
        mk, err = res["mark"]
        mark = fnum(mk[0]["markPx"]) if mk else None
        m["mark_price"] = metric(mark, src, ts=inum(mk[0]["ts"]) if mk else None, reason=err or "no data")
        ix, err = res["idx"]
        m["index_price"] = metric(fnum(ix[0]["idxPx"]) if ix else None, src, ts=inum(ix[0]["ts"]) if ix else None,
                                  reason=err or f"no index {idx}")
        if perp:
            fr, err = res["fr"]
            f0 = fr[0] if fr else None
            if f0:
                ft, nft = inum(f0.get("fundingTime")), inum(f0.get("nextFundingTime"))
                m["funding_rate"] = metric(fnum(f0.get("fundingRate")), src, ts=inum(f0.get("ts")),
                                           unit="fraction per funding interval", note="current period")
                m["next_funding_time"] = metric(ft, src, note="OKX fundingTime = next settlement")
                m["funding_interval_hours"] = metric((nft - ft) / 3_600_000 if (ft and nft) else None, src, unit="hours",
                                                     reason="fundingTime/nextFundingTime missing")
            else:
                for k in ("funding_rate", "next_funding_time", "funding_interval_hours"):
                    m[k] = unavailable(err or "no data", src)
        else:
            for k in ("funding_rate", "next_funding_time", "funding_interval_hours"):
                m[k] = unavailable("delivery futures do not pay funding", src)
        oi, err = res["oi"]
        o0 = oi[0] if oi else None
        if o0:
            ts = inum(o0.get("ts"))
            m["open_interest"] = metric(fnum(o0.get("oiCcy")), src, unit=inst["base"], ts=ts,
                                        note=f"{o0.get('oi')} contracts")
            m["open_interest_value"] = metric(fnum(o0.get("oiUsd")), src, unit="USD", ts=ts,
                                              reason="OKX did not return oiUsd")
        else:
            m["open_interest"] = unavailable(err or "no data", src)
            m["open_interest_value"] = unavailable(err or "no data", src)
        if include_ratios:
            for key, name, note in (("ls", "long_short_account_ratio", "accounts, 5m, contract-level"),
                                    ("top", "top_trader_long_short_ratio", "top traders by position, 5m")):
                r, err = res[key]
                m[name] = (metric(fnum(r[0][1]), src, ts=inum(r[0][0]), note=note) if r
                           else unavailable(err or "no data for this contract", src))
            tk, err = res["taker"]
            if tk:
                ts, s, b = inum(tk[0][0]), fnum(tk[0][1]), fnum(tk[0][2])
                m["taker_buy_volume"] = metric(b, src, unit="USD", ts=ts, note="last 5m")
                m["taker_sell_volume"] = metric(s, src, unit="USD", ts=ts, note="last 5m")
                m["taker_buy_sell_ratio"] = metric(b / s if (b is not None and s) else None, src, ts=ts, reason="sell volume 0")
            else:
                for k in ("taker_buy_volume", "taker_sell_volume", "taker_buy_sell_ratio"):
                    m[k] = unavailable(err or "no data for this contract", src)
        else:
            for k in ("long_short_account_ratio", "top_trader_long_short_ratio", "taker_buy_volume",
                      "taker_sell_volume", "taker_buy_sell_ratio"):
                m[k] = unavailable("not requested (include_ratios=false)", src)
        return m

    async def orderbook(self, inst: dict, depth: int) -> dict:
        rows = await self._get("/api/v5/market/books", {"instId": inst["symbol"], "sz": min(depth, 400)})
        b = rows[0] if rows else {"bids": [], "asks": []}
        mt, cs = inst["market_type"], inst.get("contract_size") or 0

        def conv(levels):
            out = []
            for lv in levels[:depth]:
                p, q = float(lv[0]), float(lv[1])
                if mt.startswith("linear"):
                    q = q * cs          # contracts -> base
                elif mt.startswith("inverse"):
                    q = q * cs / p      # USD contracts -> base
                out.append([p, q])
            return out
        return {"bids": conv(b.get("bids", [])), "asks": conv(b.get("asks", [])), "ts": inum(b.get("ts"))}
