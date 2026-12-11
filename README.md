# CryptoMind AI — Phase 2: live market data

This phase connects the existing CryptoMind AI page (`frontend/CryptoMind AI.html`) to real market data through a Python FastAPI backend. The design, the tabs and all of the analysis code are unchanged: EMA/RSI/ATR/MACD, fractal swings, BOS, FVG, EQH/EQL, premium/discount, sweeps, the ±9 score, the validator, risk, backtest and paper trading. Only the data source changed.

**Status:** live spot and derivatives data from Binance, Bybit and OKX, plus CoinGecko global data and the alternative.me Fear & Greed index. None of these need API keys. News, fundamentals, on-chain data, liquidations, chart vision, AI chat, WebSockets and PostgreSQL come in later phases.

## Layout

```
cryptomind/
├── backend/
│   ├── app/
│   │   ├── main.py            FastAPI app, routes, error handlers, serves the HTML at /
│   │   ├── service.py         caching, symbol resolution, new-listing detection, response envelopes
│   │   ├── connectors/        binance.py (spot, USDⓈ-M, COIN-M) · bybit.py (spot, linear, inverse) · okx.py (SPOT, SWAP, FUTURES)
│   │   ├── providers.py       CoinGecko /global, alternative.me Fear & Greed
│   │   ├── http.py            per-provider token bucket, timeouts, 429/418 backoff, provider pause
│   │   ├── cache.py           TTL cache: in-memory, or Redis when REDIS_URL is set
│   │   ├── storage.py         SnapshotStore interface (JSON files now; PostgreSQL later)
│   │   ├── models.py          normalized Instrument model, metric() helper, intervals
│   │   ├── config.py          all settings from environment variables
│   │   └── logging_setup.py   JSON-lines structured logs
│   ├── tests/                 pytest: live API tests + mocked rate-limit tests
│   ├── requirements.txt / requirements-dev.txt / pytest.ini
├── frontend/
│   ├── CryptoMind AI.html          the existing page, patched to use live data (served at /)
│   ├── CryptoMind AI.original.html the untouched original, kept for reference
│   ├── CHANGES.diff                unified diff original → live
│   └── apply_phase2_patch.py       the exact replacements applied (each must match once)
├── Dockerfile · docker-compose.yml · .env.example
```

## Local setup

Requires Python 3.11 or newer. It was tested on 3.12.

```bash
cd cryptomind/backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp ../.env.example .env          # optional; every value has a default
uvicorn app.main:app --reload --port 8000
```

Then open http://localhost:8000/. The page loads the top 20 Binance USDT spot pairs by 24h quote volume, with 400 one-hour candles each. Use the Scanner controls to change the exchange, market type, quote, number of pairs and timeframe.

The page can also call a backend on another host: open it with `?api=https://your-backend`, and set `CORS_ORIGINS` on that backend.

Tests (these call the real exchange APIs, so they need network access and a non-US IP):

```bash
cd cryptomind/backend
python -m pytest -q                 # everything
python -m pytest -q -m "not live"   # only the offline rate-limit / cache tests
```

The live run writes the real numbers it saw (instrument counts, BTC prices, funding, OI) to `backend/var/test_report.json`.

## API

Every response has the same envelope: `source` (for example `binance:usdm`), `fetched_at` (UTC ISO‑8601), `freshness` (`real-time`, `delayed`, `historical` or `unavailable`), `cached`, `cache_age_s` and `data`. Cached real-time data older than `REALTIME_MAX_AGE_S` (15 s) is tagged `delayed`.

Metrics are never filled with 0 when a provider doesn't supply them. Futures metrics, global data and Fear & Greed use `{"value": null, "status": "unavailable", "reason": "...", "source": "..."}`. Instruments and tickers keep the null value and put the reason in an `unavailable` map (`{"field": "reason"}`). Errors return `{"status": "unavailable", "freshness": "unavailable", "reason": ..., "data": null}` with codes 400, 404, 502 or 503. The 503 response also carries `retry_after_s`.

| Endpoint | Purpose |
|---|---|
| `GET /` | The CryptoMind page |
| `GET /api/health` | Cache backend; per-provider request, retry and rate-limit counters; Binance used weight |
| `GET /api/instruments?exchange=&market_type=&quote=&status=&base=&search=&limit=&offset=` | Every discovered instrument across 3 exchanges × 5 market types (`spot`, `linear_perp`, `inverse_perp`, `linear_delivery`, `inverse_delivery`). Includes `counts` per exchange/market type and per-source `errors` |
| `GET /api/instruments/new?days=14&exchange=&market_type=` | New listings. An instrument counts as new if its listing time falls within the window (`detected_by: listing_time`), it has pre-trading status, or it appeared since the previous stored snapshot (`snapshot_diff`). The response includes `snapshot_baseline` |
| `GET /api/tickers?exchange=&market_type=spot&quote=&symbol=&status=trading&sort=quote_volume&order=desc&limit=` | Last price, 24h change %, high, low, base volume and quote volume. Rows whose sort metric is unavailable sort last |
| `GET /api/klines?exchange=binance&symbol=BTCUSDT&market_type=spot&interval=1h&limit=500` | Candles as `{t,o,h,l,c,v,closed}`. `t` is the open time in ms (UTC) and `v` is the base-asset volume. Intervals: 1m 3m 5m 15m 30m 1h 2h 4h 1d 1w 1M. `limit` can be 1–1500: Binance spot returns at most 1000, Bybit 1000, and OKX pages back through history-candles |
| `GET /api/futures/{exchange}/{symbol}?market_type=linear_perp&include_ratios=true` | Mark and index price, funding rate, next funding time, funding interval, open interest (base and quote/USD), long/short account ratio, top-trader ratio, taker buy/sell volume and ratio, and `max_leverage` |
| `GET /api/orderbook?exchange=&symbol=&market_type=&depth=50` | Bids and asks in base units, plus best bid/ask, mid, spread, spread in bps, depth in base and quote, and imbalance = (bid notional − ask notional) / total |
| `GET /api/market/global` | CoinGecko: total market cap, 24h volume, BTC/ETH dominance, 24h market-cap change (`delayed`) |
| `GET /api/market/fear-greed?limit=1` | alternative.me Fear & Greed index (`delayed`; published once a day) |

**Symbols.** You can pass the exchange-native symbol (`BTC-USDT-SWAP`, `BTCUSD_PERP`, `BTCUSDT-27MAR26`) or the unified one (`BTCUSDT`, `BTCUSD`, `BTCUSDT_261225`). The `market_type` decides which product it resolves to: `okx` + `BTCUSDT` + `linear_perp` resolves to `BTC-USDT-SWAP`, and `binance` + `BTCUSD` + `inverse_perp` resolves to `BTCUSD_PERP`.

### Known provider gaps (returned as `unavailable` with a reason)

- **Binance:** max leverage requires the signed `/leverageBracket` endpoint, which needs an API key. Spot `exchangeInfo` has no listing time, so new spot pairs are found by snapshot diff. Long/short and taker data for COIN-M is pair-level, not per contract.
- **Bybit:** there is no public endpoint for aggregated taker buy/sell volume or top-trader positioning. Spot instruments have no launch time. By default, `instruments-info` returns only instruments with Trading status.
- **OKX:** for linear derivatives, ticker quote volume is estimated as base volume × last price, and the response marks it in `estimated`.
- **Delivery futures** have no funding, so funding fields are unavailable.

## Rate limiting, caching and errors

- Each upstream host has its own client-side token bucket (`*_RPS`). One slow or banned provider never blocks the others.
- **HTTP 429:** the backend honours `Retry-After`; without it, it uses exponential backoff with jitter (capped at `HTTP_BACKOFF_MAX_S`) for up to `HTTP_MAX_RETRIES` retries. After that it pauses the provider for the retry window, and calls fail fast with 503 until the window ends.
- **HTTP 418** (Binance IP ban) is never retried. The provider is paused for `Retry-After`, with a minimum of 60 s, so the ban isn't extended.
- **Throttles reported inside a 200 body** (Bybit `retCode` 10006/10018, OKX `code` 50011/50061) are handled the same way as a 429.
- **5xx responses, timeouts and connection errors** are retried with backoff. Other 4xx responses are not retried.
- **TTL cache** (`TTL_*_S`) uses single-flight locking, so 20 simultaneous requests for the same key hit the exchange once. With `REDIS_URL` set it uses Redis; if Redis is unreachable at startup, the backend logs an error and falls back to memory.
- **Logs** go to stdout as JSON lines: one access line per API request, plus upstream warnings and errors with source, URL, status and attempt.

## What changed in the HTML

`frontend/CHANGES.diff` has the complete diff (40 targeted replacements, about 120 changed lines). In summary:

- `gen()`, its seeded RNG and the 8 hardcoded pairs are removed. Data now comes from `/api/tickers` (pair list) and `/api/klines` (400 candles per pair, fetched 6 at a time).
- The **Scanner** has new controls for exchange, market type, quote, Top N by 24h quote volume and timeframe. The pair list comes from discovery; the default is the top 20 Binance USDT spot pairs. Price, 24h change and volume now come from the live ticker. Pairs with fewer than 100 closed candles (fresh listings) are skipped, and the banner lists them.
- **Analysis** uses closed candles only, so the forming candle is excluded. The report now names the real exchange, market type, timeframe and last-closed-candle time.
- **Futures** shows live mark, funding and OI value in the table. When a row is clicked, the detail panel adds index price, next funding time, funding interval, OI, long/short, top-trader and taker ratios. The funding input is pre-filled with the live rate converted to per-8h, and you can still edit it. In Spot mode, the futures view uses each pair's linear-perp counterpart. If no counterpart exists, it shows DATA UNAVAILABLE.
- **Paper:** "Step market one bar" (which used `Math.random`) is now **"Refresh live candles"**. It re-downloads candles and tickers and checks each open trade's stop and TP2 against every bar since entry, including the forming bar. Trade PnL uses the latest live price.
- The **banner** and **Connect** tab now describe what is live and what isn't, and show the source, fetch time and freshness of the loaded data. If the backend is unreachable, the page says so and shows no data; there is no simulated fallback.
- **Backtest:** the colour palette now wraps for more than 8 pairs, and there is a guard for when no pairs are loaded.

## Deployment notes

- **Host outside the US.** Binance (`api.binance.com`, `fapi`, `dapi`) and Bybit block US IP addresses (HTTP 451/403). Some regions also restrict OKX. Choose a region such as Singapore, Tokyo, Frankfurt or London; Phase 2 was verified from Singapore. Most cloud providers' us-* regions will fail.
- **Docker:**
  ```bash
  docker build -t cryptomind .
  docker run -p 8000:8000 --env-file .env -v cryptomind-data:/data cryptomind
  # or, with Redis:
  docker compose up --build
  ```
  The image runs as a non-root user, keeps snapshots on the `/data` volume and has a `/api/health` healthcheck.
- **Workers:** run one Uvicorn worker per container, or use Redis. With the in-memory cache, each worker has its own cache and its own rate-limit budget, and all of them share the same IP's exchange limits.
- **Snapshots:** new-listing diffs persist in `SNAPSHOT_DIR`. Mount it on a volume, or the baseline resets when the container is recreated.
- **Behind a proxy:** run behind HTTPS (Caddy, nginx or the platform's load balancer). The API is read-only and holds no secrets. If the frontend is served from another origin, set `CORS_ORIGINS`.
- **Future database:** PostgreSQL will slot in by implementing `storage.SnapshotStore` and switching `make_store()` on `DATABASE_URL`. That phase will also add the OHLCV, signal-history, watchlist and paper-trade tables.

## Not built yet (later phases)

News and sentiment, fundamentals and on-chain data, liquidation data and heatmaps, OI change history, spot-futures basis, cross-exchange comparison UI, WebSocket streaming, PostgreSQL storage, the AI chart scanner (vision), AI chat, alerts, and authentication. Real-money order execution is disabled; the backend has no order endpoints at all.
