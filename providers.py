"""Market-wide providers: CoinGecko (global market) and alternative.me (Fear & Greed)."""
from __future__ import annotations

from .config import Settings
from .http import HttpClient as _Http
from .models import fnum, inum, metric


class GlobalMarketProvider:
    def __init__(self, settings: Settings):
        headers = {"x-cg-demo-api-key": settings.coingecko_api_key} if settings.coingecko_api_key else None
        self.cg = _Http("coingecko", rps=settings.coingecko_rps, timeout=settings.http_timeout_s,
                        max_retries=settings.max_retries, backoff_base=settings.backoff_base_s,
                        backoff_max=settings.backoff_max_s, headers=headers)
        self.alt = _Http("alternative.me", rps=settings.alternative_rps, timeout=settings.http_timeout_s,
                         max_retries=settings.max_retries, backoff_base=settings.backoff_base_s,
                         backoff_max=settings.backoff_max_s)
        self.cg_url, self.alt_url = settings.coingecko_url, settings.alternative_url

    def clients(self):
        return [self.cg, self.alt]

    async def global_market(self) -> dict:
        d = (await self.cg.get_json(self.cg_url + "/api/v3/global"))["data"]
        ts = inum(d.get("updated_at"))
        ts = ts * 1000 if ts else None
        src = "coingecko"
        mc, vol, pct = d.get("total_market_cap", {}), d.get("total_volume", {}), d.get("market_cap_percentage", {})
        return {
            "total_market_cap_usd": metric(fnum(mc.get("usd")), src, unit="USD", ts=ts),
            "total_volume_24h_usd": metric(fnum(vol.get("usd")), src, unit="USD", ts=ts),
            "btc_dominance_pct": metric(fnum(pct.get("btc")), src, unit="%", ts=ts),
            "eth_dominance_pct": metric(fnum(pct.get("eth")), src, unit="%", ts=ts),
            "market_cap_change_24h_pct": metric(fnum(d.get("market_cap_change_percentage_24h_usd")), src, unit="%", ts=ts),
            "active_cryptocurrencies": metric(inum(d.get("active_cryptocurrencies")), src, ts=ts),
            "markets": metric(inum(d.get("markets")), src, ts=ts),
            "_provider_ts": ts,
        }

    async def fear_greed(self, limit: int = 1) -> dict:
        body = await self.alt.get_json(self.alt_url + "/fng/", {"limit": limit})
        rows = body.get("data") or []
        src = "alternative.me"
        if not rows:
            return {"value": metric(None, src, reason="alternative.me returned no data"), "history": []}
        r0 = rows[0]
        ts = inum(r0.get("timestamp"))
        ts = ts * 1000 if ts else None
        return {
            "value": metric(inum(r0.get("value")), src, unit="0-100", ts=ts),
            "classification": metric(r0.get("value_classification"), src, ts=ts),
            "time_until_update_s": metric(inum(r0.get("time_until_update")), src, unit="s"),
            "history": [{"value": inum(r.get("value")), "classification": r.get("value_classification"),
                         "ts": (inum(r.get("timestamp")) or 0) * 1000} for r in rows],
            "_provider_ts": ts,
        }
