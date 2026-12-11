"""CryptoMind AI backend (Phase 2: live market data).

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8000   (from the backend/ directory)
"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from .cache import make_cache
from .config import Settings, get_settings
from .connectors import BinanceConnector, BybitConnector, OkxConnector, UnsupportedError
from .http import RateLimitedError, UpstreamError
from .logging_setup import setup_logging
from .models import iso
from .providers import GlobalMarketProvider
from .service import BadRequestError, MarketService, NotFoundError
from .storage import make_store

log = logging.getLogger("cryptomind.api")


def build_service(settings: Settings, cache) -> MarketService:
    connectors = {c.name: c for c in (BinanceConnector(settings), BybitConnector(settings), OkxConnector(settings))}
    return MarketService(settings, cache, make_store(settings.snapshot_dir), connectors, GlobalMarketProvider(settings))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    cache = await make_cache(settings.redis_url)
    app.state.svc = build_service(settings, cache)
    log.info("startup", extra={"cache": cache.backend, "exchanges": list(app.state.svc.connectors)})
    yield
    svc: MarketService = app.state.svc
    for c in svc.connectors.values():
        for cl in c.clients():
            await cl.aclose()
    for cl in svc.gp.clients():
        await cl.aclose()
    await cache.close()


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    app = FastAPI(title="CryptoMind AI – market data API", version="0.2.0", lifespan=lifespan)
    app.state.settings = settings
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
                           allow_methods=["GET"], allow_headers=["*"])

    def err(status: int, source: str, reason: str, **extra) -> JSONResponse:
        return JSONResponse(status_code=status, content={
            "source": source, "fetched_at": iso(), "freshness": "unavailable", "status": "unavailable",
            "reason": reason, "data": None, **extra})

    @app.exception_handler(RateLimitedError)
    async def _rl(request: Request, e: RateLimitedError):
        log.error("rate limited", extra={"path": request.url.path, "source": e.source, "retry_after_s": e.retry_after})
        return err(503, e.source, e.message, retry_after_s=round(e.retry_after, 1))

    @app.exception_handler(UpstreamError)
    async def _up(request: Request, e: UpstreamError):
        log.error("upstream error", extra={"path": request.url.path, "source": e.source, "error": e.message[:300]})
        return err(502, e.source, e.message)

    @app.exception_handler(NotFoundError)
    async def _nf(request: Request, e: NotFoundError):
        return err(404, "cryptomind", str(e))

    @app.exception_handler(BadRequestError)
    async def _br(request: Request, e: BadRequestError):
        return err(400, "cryptomind", str(e))

    @app.exception_handler(UnsupportedError)
    async def _us(request: Request, e: UnsupportedError):
        return err(400, "cryptomind", str(e))

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        t0 = time.monotonic()
        try:
            resp = await call_next(request)
        except Exception:
            log.exception("unhandled error", extra={"path": request.url.path})
            return err(500, "cryptomind", "internal error (see server log)")
        if request.url.path.startswith("/api"):
            log.info("request", extra={"path": request.url.path, "query": str(request.url.query)[:200],
                                       "status": resp.status_code, "ms": round((time.monotonic() - t0) * 1000)})
        return resp

    svc = lambda: app.state.svc  # noqa: E731

    @app.get("/", include_in_schema=False)
    async def index():
        p = Path(settings.frontend_file)
        if not p.exists():
            return err(404, "cryptomind", f"frontend file not found: {p}")
        return FileResponse(p, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "fetched_at": iso(), **svc().health()}

    @app.get("/api/instruments")
    async def instruments(exchange: Optional[str] = None, market_type: Optional[str] = None,
                          quote: Optional[str] = Query(None, description="comma list, e.g. USDT,USDC"),
                          status: Optional[str] = Query(None, description="trading, pre_trading, halted, settling, delivering, closed"),
                          base: Optional[str] = None, search: Optional[str] = None,
                          limit: int = Query(5000, ge=1, le=20000), offset: int = Query(0, ge=0)):
        return await svc().instruments_query(exchange, market_type, quote, status, base, search, limit, offset)

    @app.get("/api/instruments/new")
    async def instruments_new(days: Optional[int] = Query(None, ge=1, le=365), exchange: Optional[str] = None,
                              market_type: Optional[str] = None):
        return await svc().new_listings(days, exchange, market_type)

    @app.get("/api/tickers")
    async def tickers(exchange: Optional[str] = None, market_type: str = "spot", quote: Optional[str] = None,
                      symbol: Optional[str] = None, status: Optional[str] = "trading",
                      sort: Optional[str] = "quote_volume", order: str = "desc",
                      limit: int = Query(500, ge=1, le=10000)):
        return await svc().tickers(exchange, market_type, quote, symbol, status, sort, order, limit)

    @app.get("/api/klines")
    async def klines(exchange: str = "binance", symbol: str = "BTCUSDT", market_type: str = "spot",
                     interval: str = "1h", limit: int = 500):
        return await svc().klines(exchange, symbol, market_type, interval, limit)

    @app.get("/api/futures/{exchange}/{symbol}")
    async def futures(exchange: str, symbol: str, market_type: str = "linear_perp", include_ratios: bool = True):
        return await svc().futures(exchange, symbol, market_type, include_ratios)

    @app.get("/api/orderbook")
    async def orderbook(exchange: str = "binance", symbol: str = "BTCUSDT", market_type: str = "spot",
                        depth: int = 50):
        return await svc().orderbook(exchange, symbol, market_type, depth)

    @app.get("/api/market/global")
    async def market_global():
        return await svc().global_market()

    @app.get("/api/market/fear-greed")
    async def fear_greed(limit: int = Query(1, ge=1, le=30)):
        return await svc().fear_greed(limit)

    return app


app = create_app()
