"""Live discovery tests: these call the real Binance / Bybit / OKX public APIs."""
import json
from pathlib import Path

import pytest

from .conftest import assert_envelope, make_client

pytestmark = pytest.mark.live

EXPECTED = {
    "binance": ["spot", "linear_perp", "inverse_perp", "linear_delivery", "inverse_delivery"],
    "bybit": ["spot", "linear_perp", "inverse_perp", "linear_delivery", "inverse_delivery"],
    "okx": ["spot", "linear_perp", "inverse_perp", "linear_delivery", "inverse_delivery"],
}


def test_instrument_counts_per_exchange_and_market_type(client, report):
    r = client.get("/api/instruments", params={"limit": 1})
    assert r.status_code == 200
    j = r.json()
    assert_envelope(j)
    assert j["errors"] == [], j["errors"]
    report["instrument_counts"] = j["counts"]
    report["instrument_total"] = j["total"]
    print("\nINSTRUMENT COUNTS:", json.dumps(j["counts"]), "total", j["total"])
    for ex, mts in EXPECTED.items():
        for mt in mts:
            n = j["counts"][ex][mt]
            assert n is not None and n > 0, f"{ex} {mt}: {n}"
    # dynamic discovery, not a short hardcoded list
    assert j["counts"]["binance"]["spot"] > 500
    assert j["counts"]["binance"]["linear_perp"] > 200
    assert j["counts"]["bybit"]["linear_perp"] > 200
    assert j["counts"]["okx"]["spot"] > 300


def test_inverse_and_delivery_contracts_found(client, report):
    found = {}
    for mt in ("inverse_perp", "inverse_delivery", "linear_delivery"):
        j = client.get("/api/instruments", params={"market_type": mt, "base": "BTC"}).json()
        assert j["total"] > 0, mt
        found[mt] = sorted({(i["exchange"], i["symbol"]) for i in j["data"]})[:6]
        for i in j["data"]:
            assert i["market_type"] == mt
            assert i["contract_size"] is not None
            if mt.endswith("delivery"):
                assert i["expiry_time"], i
            if mt.startswith("inverse"):
                assert i["quote"] == "USD" and i["settle"] == "BTC", i
    report["sample_inverse_delivery"] = found
    print("\nSAMPLE BTC inverse/delivery:", found)


def test_instrument_model_and_unavailable_reasons(client):
    j = client.get("/api/instruments", params={"exchange": "binance", "market_type": "spot", "quote": "USDT",
                                               "status": "trading", "limit": 50}).json()
    assert j["total"] > 100
    for i in j["data"]:
        assert i["quote"] == "USDT" and i["status"] == "trading"
        assert i["tick_size"] and i["lot_size"]
        # Binance spot has no listing time: null + a reason, never 0
        assert i["listing_time"] is None and "listing_time" in i["unavailable"]
    j = client.get("/api/instruments", params={"exchange": "bybit", "market_type": "linear_perp", "limit": 20}).json()
    for i in j["data"]:
        assert i["max_leverage"] and i["max_leverage"] > 1
        assert i["listing_time"] and i["listing_time_iso"]
        assert i["funding_interval_hours"]


def test_new_listings_by_listing_time(client, report):
    j = client.get("/api/instruments/new", params={"days": 30}).json()
    assert_envelope(j)
    assert j["errors"] == []
    report["new_listings_30d"] = j["total"]
    report["new_listings_30d_sample"] = [(i["exchange"], i["market_type"], i["symbol"], i.get("listing_time_iso"),
                                          i["detected_by"]) for i in j["data"][:8]]
    for i in j["data"]:
        assert i["detected_by"]


def test_new_listings_by_snapshot_diff(tmp_path):
    """A symbol missing from the previous stored snapshot is reported as newly listed."""
    snap = str(tmp_path)
    with make_client(snap) as c:
        c.get("/api/instruments", params={"exchange": "bybit", "market_type": "spot"})  # first snapshot
    p = Path(snap) / "snapshot_bybit_spot.json"
    prev = json.loads(p.read_text())
    assert "BTCUSDT" in prev["symbols"]
    prev["symbols"].remove("BTCUSDT")
    prev["taken_at"] -= 3_600_000
    p.write_text(json.dumps(prev))
    with make_client(snap) as c:  # fresh process cache -> refetch -> diff against stored snapshot
        j = c.get("/api/instruments/new", params={"exchange": "bybit", "market_type": "spot"}).json()
    hit = [i for i in j["data"] if i["symbol"] == "BTCUSDT"]
    assert hit and "snapshot_diff" in hit[0]["detected_by"], j["data"][:3]
    assert j["snapshot_baseline"]["bybit:spot"]["previous_snapshot_at"]
