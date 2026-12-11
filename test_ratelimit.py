"""Rate-limit / backoff handling with mocked upstreams (no network)."""
import time

import httpx
import pytest
import respx

from app.connectors.bybit import _throttled as bybit_throttled
from app.http import HttpClient, RateLimitedError, TokenBucket, UpstreamError

from .conftest import make_client

URL = "https://api.example.test/v1/thing"


def mk(**kw):
    return HttpClient("test", rps=100, timeout=2, max_retries=kw.pop("max_retries", 3), backoff_base=0.01,
                      backoff_max=0.05, **kw)


@respx.mock
async def test_429_then_success_retries_with_backoff():
    route = respx.get(URL).mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(429),
        httpx.Response(200, json={"ok": 1}),
    ])
    c = mk()
    assert await c.get_json(URL) == {"ok": 1}
    assert route.call_count == 3
    assert c.stats["rate_limited"] == 2 and c.stats["retries"] == 2
    await c.aclose()


@respx.mock
async def test_persistent_429_raises_and_pauses_provider():
    route = respx.get(URL).mock(return_value=httpx.Response(429, headers={"Retry-After": "30"}))
    c = mk(max_retries=2)
    t0 = time.monotonic()
    with pytest.raises(RateLimitedError) as ei:
        await c.get_json(URL)
    assert route.call_count == 3                      # 1 try + 2 retries
    assert time.monotonic() - t0 < 1                  # sleeps are capped by backoff_max
    assert ei.value.retry_after == 30
    # provider is now paused: the next call fails fast without hitting the API
    with pytest.raises(RateLimitedError):
        await c.get_json(URL)
    assert route.call_count == 3
    await c.aclose()


@respx.mock
async def test_418_ip_ban_is_not_retried():
    route = respx.get(URL).mock(return_value=httpx.Response(418, headers={"Retry-After": "120"}))
    c = mk()
    with pytest.raises(RateLimitedError) as ei:
        await c.get_json(URL)
    assert route.call_count == 1 and ei.value.retry_after == 120
    assert c.blocked_until - time.monotonic() > 100
    await c.aclose()


@respx.mock
async def test_body_level_throttle_bybit_10006():
    route = respx.get(URL).mock(side_effect=[
        httpx.Response(200, json={"retCode": 10006, "retMsg": "Too many visits"}),
        httpx.Response(200, json={"retCode": 0, "result": {}}),
    ])
    c = mk(throttle_check=bybit_throttled)
    assert (await c.get_json(URL))["retCode"] == 0
    assert route.call_count == 2 and c.stats["rate_limited"] == 1
    await c.aclose()


@respx.mock
async def test_5xx_and_timeout_retry_then_4xx_no_retry():
    route = respx.get(URL).mock(side_effect=[httpx.ConnectTimeout("t"), httpx.Response(502), httpx.Response(200, json=[1])])
    c = mk()
    assert await c.get_json(URL) == [1]
    assert route.call_count == 3
    bad = respx.get(URL + "/bad").mock(return_value=httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."}))
    with pytest.raises(UpstreamError) as ei:
        await c.get_json(URL + "/bad")
    assert bad.call_count == 1 and ei.value.status_code == 400
    await c.aclose()


async def test_token_bucket_spaces_requests():
    b = TokenBucket(rate=20, burst=1)
    t0 = time.monotonic()
    for _ in range(6):
        await b.acquire()
    assert time.monotonic() - t0 >= 0.2  # 5 waits of ~50 ms


def test_api_returns_503_unavailable_on_upstream_rate_limit(tmp_path):
    with respx.mock(assert_all_called=False) as rx:
        rx.get(url__regex=r"https://api\.alternative\.me/.*").mock(
            return_value=httpx.Response(429, headers={"Retry-After": "7"}))
        with make_client(str(tmp_path), max_retries=1, backoff_max_s=0.05) as c:
            r = c.get("/api/market/fear-greed")
    assert r.status_code == 503
    j = r.json()
    assert j["status"] == "unavailable" and j["data"] is None and j["freshness"] == "unavailable"
    assert j["source"] == "alternative.me" and j["retry_after_s"] == 7


async def test_cache_falls_back_to_memory_when_redis_unreachable():
    from app.cache import MemoryCache, make_cache

    c = await make_cache("redis://127.0.0.1:1/0")  # nothing listens on port 1
    assert isinstance(c, MemoryCache)
    await c.set("k", {"a": 1}, ttl=5)
    v, stored = await c.get("k")
    assert v == {"a": 1} and stored <= time.time()


async def test_redis_cache_roundtrip_with_fakeredis():
    fakeredis = pytest.importorskip("fakeredis")
    from app.cache import RedisCache

    c = RedisCache("redis://localhost:6379/0")
    c.r = fakeredis.FakeAsyncRedis()  # in-process Redis protocol emulation, no server needed
    await c.ping()
    await c.set("kl:test", [{"t": 1, "c": 2.5}], ttl=5)
    v, stored = await c.get("kl:test")
    assert v == [{"t": 1, "c": 2.5}] and abs(stored - time.time()) < 5
    assert await c.r.ttl("cryptomind:kl:test") <= 5
    assert await c.get("missing") is None
    await c.close()
