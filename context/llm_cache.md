# CONTEXT: LLM Response Cache
# Load this module when working on: utils/llm_cache.py, agents/base.py
# (cache integration), backtest/backtester.py, or any cache-related task.

## Purpose

Makes backtesting economically viable. Without cache, a 2-year backtest
costs ~$500. With cache, the first run costs ~$15 for 3 months.
Subsequent runs on the same date range cost $0.

---

## Cache Table

`llm_response_cache` in SQLite (11th table in db/schema.sql).
Unique index on `cache_key` for fast lookups.

## Cache Key (utils/llm_cache.py)

SHA-256 hash of the composite string:
```
{agent}|{prompt_version}|{prompt_content_hash}|{ticker}|{trade_date}|{sha256(user_prompt[:500])}
```

### Key components
- `agent` — e.g. "news_analyst", "technical_analyst"
- `prompt_version` — e.g. "news_analyst_v1"
- `prompt_content_hash` — SHA-256 of actual prompt file contents
- `ticker` — e.g. "AAPL"
- `trade_date` — e.g. "2024-03-15"
- `user_prompt_hash` — SHA-256 of first 500 chars of user prompt

### Auto-invalidation
The `prompt_content_hash` is computed from the actual prompt file contents.
If a developer edits a prompt file without bumping the version string,
the cache auto-invalidates because the hash changes.

If the prompt file is missing (e.g. deleted), falls back to hashing the
version string with a WARNING log.

---

## Two Independent Flags on AnalystAgent

| Flag | Controls | Default | Set by |
|------|----------|---------|--------|
| `_use_cache: bool` | Cache lookup/store | `False` | backtester only |
| `_backtest_mode: bool` | Model selection | `False` | backtester only |

### Cache behavior in _call_llm()
1. If `_use_cache=True`: compute cache key → check `get_cached_response()`
2. Cache HIT → build LLMResponse from cached data, log at cost=0
3. Cache MISS → call provider normally → `insert_cached_response()` → log at actual cost
4. If `_use_cache=False`: skip cache entirely, always call provider

### Safety guarantees
- Backtester sets both flags to `True`
- Scheduler and orchestrator NEVER set either flag
- Live trading always uses fresh Claude calls — zero risk of stale data

---

## Cost Estimates

| Scenario | Cost |
|----------|------|
| Per ticker per day (uncached) | ~$0.048 |
| Full validate split (520 days × 20 tickers) | ~$499 uncached |
| Phase 1 (5 tickers × 3 months) | ~$15 first run |
| Any subsequent run on same date range | $0 |

Breakdown per ticker per day:
- 3 analyst calls (haiku): ~$0.003
- 2 researcher calls (sonnet): ~$0.030
- 1 trader call (sonnet): ~$0.015

---

## Neutral Signal Gate

If all 3 analyst signals are 0 (neutral), the orchestrator skips bull/bear
researchers and trader entirely — returns HOLD directly.

Effect: saves ~60% of LLM calls on low-signal days (only 3 haiku calls
instead of 3 haiku + 2 sonnet + 1 sonnet = 6 total).

---

## Dry-Run Cost Estimator (utils/llm_cache.py)

```python
estimate_backtest_cost(split, tickers=None) -> dict
```
Counts trading days × tickers × 6 agents. Subtracts cached combinations.
Returns dict with `total_calls`, `cached`, `uncached`, `estimated_cost`.

CLI: `python backtest/backtester.py --split validate --dry-run`

---

## db.py Functions for Cache

```python
get_cached_response(cache_key: str) -> dict | None
insert_cached_response(cache_key, agent, prompt_version,
                       ticker, trade_date, model,
                       raw_response, input_tokens,
                       output_tokens) -> None
```
