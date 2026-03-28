# CONTEXT: Data Pipeline
# Load this module when working on: pipeline.py, OHLCV fetching, news fetching,
# daily snapshots, data caching, or any task that reads/writes price or news data.

## Core Function Signatures (already built in pipeline/pipeline.py)

```python
fetch_ohlcv(tickers, start, end, save=True) -> dict[str, pd.DataFrame]
load_ohlcv(ticker) -> pd.DataFrame | None
fetch_news_for_day(ticker, trade_date, max_articles=10, use_cache=True) -> list[dict]
get_daily_snapshot(ticker, trade_date) -> dict
build_universe_snapshots(trade_date) -> dict[str, dict]
```

## Snapshot Output Schema (what agents receive)
```json
{
  "ticker": "AAPL",
  "trade_date": "2024-03-15",
  "ohlcv_today": { "date": "2024-03-14", "open": 172.1, "high": 174.3,
                   "low": 171.8, "close": 173.5, "volume": 58200000 },
  "ohlcv_5d":  [ ...5 rows, same schema as ohlcv_today... ],
  "ohlcv_20d": [ ...20 rows... ],
  "news": [
    { "headline": "...", "summary": "...", "url": "...",
      "author": "...", "created_at": "...", "symbols": ["AAPL"] }
  ]
}
```

## Lookahead-Safety Rules (never relax these)
- News window: midnight ET → 09:30 ET on trade_date ONLY
- OHLCV filter: `df[df.index < trade_date]` — strict less-than
- Previous close is always `df_past.iloc[-1]` — the day BEFORE trade_date
- Fallback: if <2 news articles, extend window to 48h prior of midnight ET

## Caching
- OHLCV: `data/ohlcv/{ticker}.parquet`
- News: `data/news/{ticker}/{YYYY-MM-DD}.json`
- Fundamentals: `data/fundamentals/{ticker}.json`
- Always check cache before fetching — never re-download unnecessarily
- Cache is considered valid indefinitely for historical dates
- Base data directory is configurable via `DATA_DIR` env var (default: `data`).
  `pipeline/pipeline.py` and `agents/fundamentals_analyst.py` both read `DATA_DIR`.

## News Article Quality Filters
Three filters run on every `fetch_news_for_day()` return (both cache-hit and API-fetch paths).
Raw articles stay in the JSON cache; filters re-apply on every read so parameters can be tuned.

**Order:** empty summary → relevance → deduplication

| Filter | Config key | Default | What it does |
|--------|-----------|---------|-------------|
| Empty summary | `data.news_filters.empty_summary_min_words` | 10 | Strips URLs, drops articles with < N words of actual content |
| Relevance | `data.news_filters.relevance_enabled` | true | Checks ticker symbol or company name in headline + first 200 chars of summary. Short tickers (V, MA, HD) use company name only |
| Deduplication | `data.news_filters.dedup_enabled` / `dedup_threshold` | true / 0.6 | Jaccard similarity on headline word sets; keeps longer summary |

**Company name lookup:** `TICKER_NAMES` dict in `pipeline/pipeline.py` — 20 universe tickers + SPY.

**Known limitation:** JPM conference hosting mentions pass the relevance filter because "J.P. Morgan" appears in headlines like "CSX to Address J.P. Morgan Conference". These are tangential, not irrelevant, but inflate article count.

## News Provider: Finnhub (active)
- Provider set via `config.yaml` → `data.news_provider: "finnhub"`
- Endpoint: `GET https://finnhub.io/api/v1/company-news`
- Auth: `token` query param from `FINNHUB_API_KEY` env var
- Params: `symbol`, `from` (YYYY-MM-DD), `to` (YYYY-MM-DD) — date-only, no time
- **Client-side time filtering is CRITICAL:** Finnhub returns all articles for calendar
  days; must filter by UNIX timestamp → ET conversion to enforce `[window_start, window_end)`
- Rate limit: 60 calls/min (free tier); `FINNHUB_RATE_LIMIT_SLEEP` env var (default 1.0s)
- 429 retry: 2 attempts, 60s wait between
- Historical depth: ~1 year on free tier
- Field mapping: `source→author`, `datetime(UNIX)→created_at(ET ISO)`, `related(csv)→symbols(list)`

## News Provider: Tiingo (available, requires Power plan $30/mo)
- Same dispatch pattern as Finnhub; server-side time filtering via ISO datetime params
- Free tier returns 403 for news endpoint

## yfinance Quirks to Handle
- Use `auto_adjust=True` always (splits + dividends)
- Flatten MultiIndex columns: `df.columns = df.columns.get_level_values(0)`
- Rename to lowercase: `df.rename(columns=str.lower)`
- Rate limit: sleep 0.3s between tickers
 
## Out-of-Sample Split (read-only reference here)
- Train: 2018-01-01 → 2021-12-31
- Validate: 2022-01-01 → 2023-12-31
- Test: 2024-01-01 → 2024-12-31 (never used for tuning)

## Evaluation Harness
See `context/evaluation.md`. Both harnesses use `load_ohlcv()` and `_filter_ohlcv_before()` for lookahead-safe forward returns.
