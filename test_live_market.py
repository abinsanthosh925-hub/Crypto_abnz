"""Live market-data tests against the real exchange APIs."""
import pytest

from .conftest import assert_envelope

pytestmark = pytest.mark.live

KLINE_CASES = [
    ("binance", "spot", "BTCUSDT"), ("bybit", "spot", "BTCUSDT"), ("okx", "spot", "BTCUSDT"),
    ("binance", "linear_perp", "BTCUSDT"), ("bybit", "linear_perp", "BTCUSDT"), ("okx", "linear_perp", "BTCUSDT"),
    ("binance", "inverse_perp", "BTCUSD"), ("bybit", "inverse_perp", "BTCUSD"), ("okx", "inverse_perp", "BTCUSD"),
]


@pytest.mark.parametrize("exchange,mt,symbol", KLINE_CASES)
def test_klines_btc(client, report, exchange, mt, symbol):
    r = client.get("/api/klines", params={"exchange": exchange, "market_type": mt, "symbol": symbol,
                                          "interval": "1h", "limit": 400})
    assert r.status_code == 200, r.text
    j = r.json()
    assert_envelope(j)
    c = j["data"]
    assert len(c) == 400, len(c)
    ts = [x["t"] for x in c]
    assert ts == sorted(ts) and len(set(ts)) == len(ts)
    assert all(b - a == 3_600_000 for a, b in zip(ts, ts[1:]))
    for x in c:
        assert set(x) == {"t", "o", "h", "l", "c", "v", "closed"}
        assert x["h"] >= max(x["o"], x["c"]) and x["l"] <= min(x["o"], x["c"]) and x["v"] >= 0
    assert all(x["closed"] for x in c[:-1])
    assert j["freshness"] == "real-time"
    assert 1_000 < c[-1]["c"] < 10_000_000
    report.setdefault("klines_btc_last_close", {})[f"{exchange}:{mt}:{j['symbol']}"] = [c[-1]["t"], c[-1]["c"]]


@pytest.mark.parametrize("interval", ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d", "1w", "1M"])
@pytest.mark.parametrize("exchange", ["binance", "bybit", "okx"])
def test_all_intervals(client, exchange, interval):
    j = client.get("/api/klines", params={"exchange": exchange, "symbol": "BTCUSDT", "interval": interval, "limit": 5}).json()
    assert j.get("count") == 5, j
    assert j["freshness"] == "real-time", j["freshness"]


@pytest.mark.parametrize("exchange", ["binance", "bybit", "okx"])
def test_funding_and_open_interest_btc_perp(client, report, exchange):
    r = client.get(f"/api/futures/{exchange}/BTCUSDT", params={"market_type": "linear_perp"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert_envelope(j)
    m = j["data"]
    for k in ("mark_price", "index_price", "funding_rate", "next_funding_time", "open_interest", "open_interest_value"):
        assert m[k]["status"] == "ok" and m[k]["value"] is not None, (k, m[k])
    assert abs(m["funding_rate"]["value"]) < 0.05
    assert m["open_interest"]["value"] > 0 and m["open_interest_value"]["value"] > 1e6
    assert abs(m["mark_price"]["value"] / m["index_price"]["value"] - 1) < 0.02
    report.setdefault("futures_btcusdt", {})[exchange] = {
        k: m[k]["value"] for k in ("mark_price", "funding_rate", "open_interest", "open_interest_value",
                                   "long_short_account_ratio", "taker_buy_sell_ratio")}
    report.setdefault("futures_unavailable", {})[exchange] = j["unavailable_metrics"]


def test_unavailable_metric_path(client, report):
    # Bybit has no public aggregated taker-volume endpoint -> null + status unavailable + reason, never 0
    m = client.get("/api/futures/bybit/BTCUSDT").json()["data"]
    for k in ("taker_buy_volume", "taker_sell_volume", "taker_buy_sell_ratio", "top_trader_long_short_ratio"):
        assert m[k]["value"] is None and m[k]["status"] == "unavailable" and m[k]["reason"], m[k]
    # Delivery futures pay no funding -> unavailable with a reason
    inst = client.get("/api/instruments", params={"exchange": "binance", "market_type": "inverse_delivery",
                                                  "base": "BTC"}).json()["data"][0]
    j = client.get(f"/api/futures/binance/{inst['symbol']}", params={"market_type": "inverse_delivery"}).json()
    assert j["data"]["funding_rate"] == {"value": None, "status": "unavailable",
                                         "reason": "delivery futures do not pay funding", "source": "binance:coinm"}
    assert j["data"]["mark_price"]["status"] == "ok"
    # Binance max leverage needs a signed endpoint -> unavailable with reason
    j = client.get("/api/futures/binance/BTCUSDT").json()
    assert j["max_leverage"]["status"] == "unavailable" and "API key" in j["max_leverage"]["reason"]
    report["unavailable_example"] = m["taker_buy_volume"]
    # spot instrument has no futures metrics -> 400 with unavailable body
    r = client.get("/api/futures/binance/BTCUSDT", params={"market_type": "spot"})
    assert r.status_code == 400 and r.json()["status"] == "unavailable"
    r = client.get("/api/klines", params={"exchange": "okx", "symbol": "NOTAREALCOINUSDT"})
    assert r.status_code == 404 and r.json()["freshness"] == "unavailable"


def test_tickers_top_usdt_by_quote_volume(client, report):
    j = client.get("/api/tickers", params={"exchange": "binance", "market_type": "spot", "quote": "USDT", "limit": 20}).json()
    assert_envelope(j)
    rows = j["data"]
    assert len(rows) == 20
    qv = [r["quote_volume"] for r in rows]
    assert qv == sorted(qv, reverse=True)
    assert "BTCUSDT" in [r["symbol"] for r in rows]
    for r in rows:
        assert r["quote"] == "USDT" and r["last"] > 0 and r["high"] >= r["low"]
    report["top5_binance_usdt_spot"] = [(r["symbol"], r["last"], round(r["quote_volume"])) for r in rows[:5]]
    for ex in ("bybit", "okx"):
        j = client.get("/api/tickers", params={"exchange": ex, "market_type": "linear_perp", "limit": 5}).json()
        assert len(j["data"]) == 5 and j["data"][0]["quote_volume"] > 0


@pytest.mark.parametrize("exchange,mt,symbol", [("binance", "spot", "BTCUSDT"), ("bybit", "linear_perp", "BTCUSDT"),
                                                ("okx", "inverse_perp", "BTCUSD")])
def test_orderbook(client, exchange, mt, symbol):
    j = client.get("/api/orderbook", params={"exchange": exchange, "market_type": mt, "symbol": symbol, "depth": 20}).json()
    assert_envelope(j)
    s = j["data"]["stats"]
    assert s["best_ask"] > s["best_bid"] > 0 and s["spread_bps"] >= 0
    assert -1 <= s["imbalance"] <= 1
    assert len(j["data"]["bids"]) == 20


def test_global_market_and_fear_greed(client, report):
    g = client.get("/api/market/global").json()
    assert_envelope(g)
    assert g["data"]["total_market_cap_usd"]["value"] > 1e11
    assert 20 < g["data"]["btc_dominance_pct"]["value"] < 90
    f = client.get("/api/market/fear-greed").json()
    assert_envelope(f)
    assert 0 <= f["data"]["value"]["value"] <= 100
    report["global"] = {"total_market_cap_usd": g["data"]["total_market_cap_usd"]["value"],
                        "btc_dominance_pct": g["data"]["btc_dominance_pct"]["value"],
                        "fear_greed": [f["data"]["value"]["value"], f["data"]["classification"]["value"]]}


def test_cache_hit(client):
    p = {"exchange": "binance", "symbol": "ETHUSDT", "interval": "1h", "limit": 10}
    a = client.get("/api/klines", params=p).json()
    b = client.get("/api/klines", params=p).json()
    assert b["cached"] is True and b["data"] == a["data"]


def test_frontend_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "CryptoMind AI" in r.text and "/api/klines" in r.text
    assert "Math.random" not in r.text
