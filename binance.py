"""Binance: Spot (api), USDⓈ-M futures (fapi) and COIN-M futures (dapi). Public endpoints only."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from ..config import Settings
from ..http import HttpClient
from ..models import candle_end_ms, fnum, inum, make_instrument, metric, now_ms, unavailable
from .base import Connector, UnsupportedError, make_ticker, safe

PERP_SENTINEL = 4133404800000  # Binance uses 2100-12-25 as "deliveryDate" for perpetuals
STATUS = {"TRADING": "trading", "PRE_TRADING": "pre_trading", "PENDING_TRADING": "pre_trading",
          "BREAK": "halted", "HALT": "halted", "AUCTION_MATCH": "halted", "SETTLING": "settling",
          "PRE_DELIVERING": "delivering", "DELIVERING": "delivering", "DELIVERED": "closed",
          "PRE_SETTLE": "settling", "CLOSE": "closed", "END_OF_DAY": "halted"}
NO_LEVERAGE = "Binance publishes leverage brackets only on the signed /leverageBracket endpoint (API key required)"
NO_SPOT_LISTING = ("Binance spot exchangeInfo has no listing time; new spot pairs are detected by "
                   "diffing against the previous stored snapshot")


def _yymmdd(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%y%m%d")


def _filters(s: dict) -> dict:
    return {f["filterType"]: f for f in s.get("filters", [])}


class BinanceConnector(Connector):
    name = "binance"
    market_types = ("spot", "linear_perp", "linear_delivery", "inverse_perp", "inverse_delivery")

    def __init__(self, settings: Settings):
        super().__init__()
        kw = dict(timeout=settings.http_timeout_s, max_retries=settings.max_retries,
                  backoff_base=settings.backoff_base_s, backoff_max=settings.backoff_max_s)
        # one bucket per host: Binance weights are counted per IP per API cluster
        self.spot = HttpClient("binance:spot", rps=settings.binance_rps, **kw)
        self.usdm = HttpClient("binance:usdm", rps=settings.binance_rps, **kw)
        self.coinm = HttpClient("binance:coinm", rps=settings.binance_rps, **kw)
        self.u_spot, self.u_usdm, self.u_coinm = settings.binance_spot_url, settings.binance_usdm_url, settings.binance_coinm_url

    def clients(self):
        return [self.spot, self.usdm, self.coinm]

    def source(self, mt: str) -> str:
        return {"spot": "binance:spot", "linear_perp": "binance:usdm", "linear_delivery": "binance:usdm"}.get(mt, "binance:coinm")

    def _ep(self, mt: str) -> tuple[HttpClient, str, str]:
        if mt == "spot":
            return self.spot, self.u_spot, "/api/v3"
        if mt.startswith("linear"):
            return self.usdm, self.u_usdm, "/fapi/v1"
        return self.coinm, self.u_coinm, "/dapi/v1"

    # ---------- instruments ----------
    async def _exchange_info(self, mt: str) -> dict:
        c, base, pre = self._ep(mt)
        params = {"showPermissionSets": "false"} if mt == "spot" else None
        key = f"ei:{base}"
        return await self.memo(key, 60, lambda: c.get_json(base + pre + "/exchangeInfo", params))

    async def _funding_info(self) -> dict[str, float]:
        async def load():
            rows = await self.usdm.get_json(self.u_usdm + "/fapi/v1/fundingInfo")
            return {r["symbol"]: float(r["fundingIntervalHours"]) for r in rows if r.get("fundingIntervalHours")}
        return await self.memo("fundingInfo", 3600, load)

    async def instruments(self, mt: str) -> list[dict]:
        if mt not in self.market_types:
            raise UnsupportedError(f"binance has no {mt}")
        ei = await self._exchange_info(mt)
        out: list[dict] = []
        if mt == "spot":
            for s in ei["symbols"]:
                f = _filters(s)
                out.append(make_instrument(
                    exchange="binance", market_type="spot", symbol=s["symbol"],
                    unified_symbol=s["baseAsset"] + s["quoteAsset"], base=s["baseAsset"], quote=s["quoteAsset"],
                    settle=None, status=STATUS.get(s["status"], "unknown"), raw_status=s["status"],
                    tick_size=fnum(f.get("PRICE_FILTER", {}).get("tickSize")),
                    lot_size=fnum(f.get("LOT_SIZE", {}).get("stepSize")),
                    min_qty=fnum(f.get("LOT_SIZE", {}).get("minQty")),
                    reasons={"listing_time": NO_SPOT_LISTING, "max_leverage": "not applicable to spot",
                             "contract_size": "not applicable to spot", "settle": "not applicable to spot"}))
            return out
        linear = mt.startswith("linear")
        fi = await self._funding_info() if mt == "linear_perp" else {}
        for s in ei["symbols"]:
            ct = s.get("contractType") or ""
            dd = s.get("deliveryDate") or PERP_SENTINEL
            is_perp = "PERPETUAL" in ct or (not ct and dd >= PERP_SENTINEL)
            if is_perp != mt.endswith("perp"):
                continue
            f = _filters(s)
            raw = s.get("status") or s.get("contractStatus") or ""
            uni = s["baseAsset"] + s["quoteAsset"] + ("" if is_perp else "_" + _yymmdd(dd))
            out.append(make_instrument(
                exchange="binance", market_type=mt, symbol=s["symbol"], unified_symbol=uni,
                base=s["baseAsset"], quote=s["quoteAsset"], settle=s.get("marginAsset"),
                status=STATUS.get(raw, "unknown"), raw_status=raw,
                listing_time=inum(s.get("onboardDate")), expiry_time=None if is_perp else inum(dd),
                contract_size=1.0 if linear else fnum(s.get("contractSize")),
                contract_size_unit=s["baseAsset"] if linear else "USD",
                tick_size=fnum(f.get("PRICE_FILTER", {}).get("tickSize")),
                lot_size=fnum(f.get("LOT_SIZE", {}).get("stepSize")),
                min_qty=fnum(f.get("LOT_SIZE", {}).get("minQty")),
                raw_contract_type=ct or None,
                funding_interval_hours=(fi.get(s["symbol"], 8.0) if mt == "linear_perp" else (8.0 if mt == "inverse_perp" else None)),
                reasons={"max_leverage": NO_LEVERAGE}))
        return out

    # ---------- tickers ----------
    async def tickers(self, mt: str, inst_by_symbol: dict[str, dict]) -> list[dict]:
        c, base, pre = self._ep(mt)
        rows = await c.get_json(base + pre + "/ticker/24hr")
        out = []
        for r in rows:
            inst = inst_by_symbol.get(r["symbol"])
            if inst is None:
                continue
            if mt.startswith("inverse"):
                cs = inst.get("contract_size")
                qv = fnum(r.get("volume")) * cs if (cs and fnum(r.get("volume")) is not None) else None
                out.append(make_ticker("binance", mt, r["symbol"], last=r.get("lastPrice"), change_pct=r.get("priceChangePercent"),
                                       high=r.get("highPrice"), low=r.get("lowPrice"), volume=r.get("baseVolume"),
                                       quote_volume=qv, ts=r.get("closeTime"),
                                       reasons={"quote_volume": "contract size unknown"}))
            else:
                out.append(make_ticker("binance", mt, r["symbol"], last=r.get("lastPrice"), change_pct=r.get("priceChangePercent"),
                                       high=r.get("highPrice"), low=r.get("lowPrice"), volume=r.get("volume"),
                                       quote_volume=r.get("quoteVolume"), ts=r.get("closeTime")))
        return out

    # ---------- klines ----------
    async def klines(self, inst: dict, interval: str, limit: int) -> list[dict]:
        self.check_interval(interval)
        mt = inst["market_type"]
        c, base, pre = self._ep(mt)
        cap = 1000 if mt == "spot" else 1500
        rows = await c.get_json(base + pre + "/klines", {"symbol": inst["symbol"], "interval": interval, "limit": min(limit, cap)})
        now = now_ms()
        vol_idx = 7 if mt.startswith("inverse") else 5  # COIN-M: index 7 = base-asset volume
        return [{"t": int(k[0]), "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4]),
                 "v": float(k[vol_idx]), "closed": int(k[6]) < now} for k in rows]

    # ---------- futures ----------
    async def futures(self, inst: dict, include_ratios: bool) -> dict[str, dict]:
        mt = inst["market_type"]
        if mt == "spot":
            raise UnsupportedError("spot instruments have no futures metrics")
        c, base, pre = self._ep(mt)
        src = self.source(mt)
        sym = inst["symbol"]
        linear = mt.startswith("linear")
        perp = mt.endswith("perp")
        tasks = {
            "prem": safe(c.get_json(base + pre + "/premiumIndex", {"symbol": sym})),
            "oi": safe(c.get_json(base + pre + "/openInterest", {"symbol": sym})),
        }
        if include_ratios:
            data = base + "/futures/data"
            if linear:
                p = {"symbol": sym, "period": "5m", "limit": 1}
                tasks["ls"] = safe(c.get_json(data + "/globalLongShortAccountRatio", p))
                tasks["top"] = safe(c.get_json(data + "/topLongShortPositionRatio", p))
                tasks["taker"] = safe(c.get_json(data + "/takerlongshortRatio", p))
            else:
                pair = sym.split("_")[0]
                p = {"pair": pair, "period": "5m", "limit": 1}
                tasks["ls"] = safe(c.get_json(data + "/globalLongShortAccountRatio", p))
                tasks["top"] = safe(c.get_json(data + "/topLongShortPositionRatio", p))
                ctype = "PERPETUAL" if perp else (inst.get("raw_contract_type") or "CURRENT_QUARTER")
                tasks["taker"] = safe(c.get_json(data + "/takerBuySellVol", {**p, "contractType": ctype}))
        res = dict(zip(tasks, await asyncio.gather(*tasks.values())))
        m: dict[str, dict] = {}
        prem, err = res["prem"]
        if isinstance(prem, list):
            prem = prem[0] if prem else None
        if prem:
            ts = inum(prem.get("time"))
            mark = fnum(prem.get("markPrice"))
            m["mark_price"] = metric(mark, src, ts=ts)
            m["index_price"] = metric(fnum(prem.get("indexPrice")), src, ts=ts)
            if perp:
                fr = fnum(prem.get("lastFundingRate"))
                m["funding_rate"] = metric(fr, src, ts=ts, unit="fraction per funding interval",
                                           note="current-period predicted rate (premiumIndex.lastFundingRate)")
                m["next_funding_time"] = metric(inum(prem.get("nextFundingTime")) or None, src)
            else:
                m["funding_rate"] = unavailable("delivery futures do not pay funding", src)
                m["next_funding_time"] = unavailable("delivery futures do not pay funding", src)
        else:
            mark = None
            for k in ("mark_price", "index_price", "funding_rate", "next_funding_time"):
                m[k] = unavailable(err or "premiumIndex empty", src)
        m["funding_interval_hours"] = (metric(inst.get("funding_interval_hours"), src, unit="hours")
                                       if perp else unavailable("delivery futures do not pay funding", src))
        oi, err = res["oi"]
        if oi:
            q = fnum(oi.get("openInterest"))
            ts = inum(oi.get("time"))
            if linear:
                m["open_interest"] = metric(q, src, unit=inst["base"], ts=ts)
                m["open_interest_value"] = metric(q * mark if (q is not None and mark) else None, src, unit=inst["quote"],
                                                  note="open_interest x mark_price", reason="mark price unavailable")
            else:
                cs = inst.get("contract_size")
                usd = q * cs if (q is not None and cs) else None
                m["open_interest"] = metric(usd / mark if (usd and mark) else None, src, unit=inst["base"], ts=ts,
                                            note="contracts x contract size / mark price", reason="mark price unavailable")
                m["open_interest_value"] = metric(usd, src, unit="USD", ts=ts, note=f"{q} contracts x {cs} USD")
        else:
            m["open_interest"] = unavailable(err or "empty", src)
            m["open_interest_value"] = unavailable(err or "empty", src)

        if not include_ratios:
            for k in ("long_short_account_ratio", "top_trader_long_short_ratio", "taker_buy_volume", "taker_sell_volume", "taker_buy_sell_ratio"):
                m[k] = unavailable("not requested (include_ratios=false)", src)
            return m
        ls, err = res["ls"]
        r0 = ls[0] if isinstance(ls, list) and ls else None
        scope = "" if linear else f", pair-level ({sym.split('_')[0]}, all contracts)"
        m["long_short_account_ratio"] = (metric(fnum(r0["longShortRatio"]), src, ts=inum(r0.get("timestamp")),
                                                note=f"global accounts, 5m{scope}; long {r0.get('longAccount')} / short {r0.get('shortAccount')}")
                                         if r0 else unavailable(err or "no data for this contract", src))
        top, err = res["top"]
        t0 = top[0] if isinstance(top, list) and top else None
        m["top_trader_long_short_ratio"] = (metric(fnum(t0["longShortRatio"]), src, ts=inum(t0.get("timestamp")), note="top traders by position, 5m" + ("" if linear else ", pair-level"))
                                            if t0 else unavailable(err or "no data for this contract", src))
        tk, err = res["taker"]
        k0 = tk[0] if isinstance(tk, list) and tk else None
        if k0 and linear:
            ts = inum(k0.get("timestamp"))
            m["taker_buy_volume"] = metric(fnum(k0.get("buyVol")), src, unit=inst["base"], ts=ts, note="last 5m")
            m["taker_sell_volume"] = metric(fnum(k0.get("sellVol")), src, unit=inst["base"], ts=ts, note="last 5m")
            m["taker_buy_sell_ratio"] = metric(fnum(k0.get("buySellRatio")), src, ts=ts, note="last 5m")
        elif k0:
            ts = inum(k0.get("timestamp"))
            b, s = fnum(k0.get("takerBuyVol")), fnum(k0.get("takerSellVol"))
            m["taker_buy_volume"] = metric(b, src, unit="contracts", ts=ts, note="last 5m, pair-level")
            m["taker_sell_volume"] = metric(s, src, unit="contracts", ts=ts, note="last 5m, pair-level")
            m["taker_buy_sell_ratio"] = metric(b / s if (b is not None and s) else None, src, ts=ts, note="buy/sell")
        else:
            for k in ("taker_buy_volume", "taker_sell_volume", "taker_buy_sell_ratio"):
                m[k] = unavailable(err or "no data for this contract", src)
        return m

    # ---------- order book ----------
    async def orderbook(self, inst: dict, depth: int) -> dict:
        mt = inst["market_type"]
        c, base, pre = self._ep(mt)
        allowed = [5, 10, 20, 50, 100, 500, 1000]
        lim = next((a for a in allowed if a >= depth), 1000)
        ob = await c.get_json(base + pre + "/depth", {"symbol": inst["symbol"], "limit": lim})
        bids = [[float(p), float(q)] for p, q in ob["bids"][:depth]]
        asks = [[float(p), float(q)] for p, q in ob["asks"][:depth]]
        if mt.startswith("inverse"):  # quantities are USD contracts -> convert to base units
            cs = inst.get("contract_size") or 0
            bids = [[p, q * cs / p] for p, q in bids]
            asks = [[p, q * cs / p] for p, q in asks]
        return {"bids": bids, "asks": asks, "ts": inum(ob.get("E") or ob.get("T"))}


def kline_closed(t: int, interval: str) -> bool:  # used by other connectors
    return candle_end_ms(t, interval) <= now_ms()
