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
- Always check cache before fetching — never re-download unnecessarily
- Cache is considered valid indefinitely for historical dates

## yfinance Quirks to Handle
- Use `auto_adjust=True` always (splits + dividends)
- Flatten MultiIndex columns: `df.columns = df.columns.get_level_values(0)`
- Rename to lowercase: `df.rename(columns=str.lower)`
- Rate limit: sleep 0.3s between tickers
 
## Out-of-Sample Split (read-only reference here)
- Train: 2018-01-01 → 2021-12-31
- Validate: 2022-01-01 → 2023-12-31
- Test: 2024-01-01 → 2024-12-31 (never used for tuning)

## Evaluation Harness (baseline vs LLM)
- `evaluation/baseline_eval.py` reads OHLCV from the same parquet cache via
  `load_ohlcv(ticker)` and computes **5-business-day forward returns**:
  - Anchor price = last close **strictly before** `trade_date`
    (same `_filter_ohlcv_before` rule as snapshots).
  - Forward price = close `horizon_days` (default 5) bars ahead.
  - Forward return = `(close_forward - close_anchor) / close_anchor`.
- Ground-truth label from forward return:
  - `+1` if forward return > 0
  - `-1` if forward return < 0
  - `0` if forward return == 0
- Baseline signal is recomputed from OHLCV using
  `TechnicalAnalyst._compute_indicators()` +
  `TechnicalAnalyst._compute_baseline()` to ensure it is purely
  deterministic and lookahead-safe.
