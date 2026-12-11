"""Runtime settings. Everything comes from environment variables (see .env.example).

No secrets live in code. Phase 2 only uses public, key-less market-data endpoints;
COINGECKO_API_KEY is optional and only raises CoinGecko's rate limit.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # optional: load a local .env when python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


def _f(name: str, default: float) -> float:
    v = os.getenv(name)
    return float(v) if v not in (None, "") else default


def _i(name: str, default: int) -> int:
    v = os.getenv(name)
    return int(v) if v not in (None, "") else default


def _s(name: str, default: str | None) -> str | None:
    v = os.getenv(name)
    return v if v not in (None, "") else default


@dataclass
class Settings:
    # networking
    http_timeout_s: float = field(default_factory=lambda: _f("HTTP_TIMEOUT_S", 10.0))
    max_retries: int = field(default_factory=lambda: _i("HTTP_MAX_RETRIES", 3))
    backoff_base_s: float = field(default_factory=lambda: _f("HTTP_BACKOFF_BASE_S", 0.5))
    backoff_max_s: float = field(default_factory=lambda: _f("HTTP_BACKOFF_MAX_S", 10.0))

    # per-exchange client-side rate limits (requests / second, burst)
    binance_rps: float = field(default_factory=lambda: _f("BINANCE_RPS", 10.0))
    bybit_rps: float = field(default_factory=lambda: _f("BYBIT_RPS", 10.0))
    okx_rps: float = field(default_factory=lambda: _f("OKX_RPS", 8.0))
    coingecko_rps: float = field(default_factory=lambda: _f("COINGECKO_RPS", 0.5))
    alternative_rps: float = field(default_factory=lambda: _f("ALTERNATIVE_RPS", 1.0))

    # base URLs (override e.g. to api1.binance.com or a proxy)
    binance_spot_url: str = field(default_factory=lambda: _s("BINANCE_SPOT_URL", "https://api.binance.com"))
    binance_usdm_url: str = field(default_factory=lambda: _s("BINANCE_USDM_URL", "https://fapi.binance.com"))
    binance_coinm_url: str = field(default_factory=lambda: _s("BINANCE_COINM_URL", "https://dapi.binance.com"))
    bybit_url: str = field(default_factory=lambda: _s("BYBIT_URL", "https://api.bybit.com"))
    okx_url: str = field(default_factory=lambda: _s("OKX_URL", "https://www.okx.com"))
    coingecko_url: str = field(default_factory=lambda: _s("COINGECKO_URL", "https://api.coingecko.com"))
    coingecko_api_key: str | None = field(default_factory=lambda: _s("COINGECKO_API_KEY", None))
    alternative_url: str = field(default_factory=lambda: _s("ALTERNATIVE_URL", "https://api.alternative.me"))

    # cache
    redis_url: str | None = field(default_factory=lambda: _s("REDIS_URL", None))
    ttl_instruments_s: int = field(default_factory=lambda: _i("TTL_INSTRUMENTS_S", 300))
    ttl_tickers_s: int = field(default_factory=lambda: _i("TTL_TICKERS_S", 5))
    ttl_klines_s: int = field(default_factory=lambda: _i("TTL_KLINES_S", 5))
    ttl_futures_s: int = field(default_factory=lambda: _i("TTL_FUTURES_S", 10))
    ttl_orderbook_s: int = field(default_factory=lambda: _i("TTL_ORDERBOOK_S", 2))
    ttl_global_s: int = field(default_factory=lambda: _i("TTL_GLOBAL_S", 120))
    ttl_feargreed_s: int = field(default_factory=lambda: _i("TTL_FEARGREED_S", 600))
    realtime_max_age_s: float = field(default_factory=lambda: _f("REALTIME_MAX_AGE_S", 15.0))

    # listings
    new_listing_days: int = field(default_factory=lambda: _i("NEW_LISTING_DAYS", 14))
    snapshot_dir: str = field(default_factory=lambda: _s("SNAPSHOT_DIR", str(BACKEND_DIR / "var" / "snapshots")))

    # app
    frontend_file: str = field(default_factory=lambda: _s("FRONTEND_FILE", str(PROJECT_DIR / "frontend" / "CryptoMind AI.html")))
    cors_origins: str = field(default_factory=lambda: _s("CORS_ORIGINS", "") or "")
    log_level: str = field(default_factory=lambda: _s("LOG_LEVEL", "INFO"))


def get_settings() -> Settings:
    return Settings()
