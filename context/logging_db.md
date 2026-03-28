# CONTEXT: Logging & Database
# Load this module when working on: db/schema.sql, db/db.py, any logging
# integration in agents, or the JSON black box file writer.

## Two Parallel Systems — Always Write Both

### 1. SQLite (db/trading.db) — structured, queryable
### 2. JSON files (logs/YYYY-MM-DD.json) — forensic, immutable, never deleted

---

## SQLite Tables (11 total) — full schemas in `db/schema.sql`

| Table | Key columns | FK |
|-------|-------------|-----|
| `agent_calls` | agent, model, prompt_version, ticker, trade_date, tokens, cost, raw_prompt/response, parse_failed | — |
| `agent_signals` | agent, ticker, trade_date, signal(-1/0/1), confidence, reasoning | → agent_calls |
| `researcher_outputs` | side(bull/bear), ticker, trade_date, conviction(1-10), thesis | → agent_calls |
| `trader_decisions` | ticker, trade_date, decision(BUY/SELL/HOLD), confidence, market_regime, bull/bear_conviction | → agent_calls |
| `trades` | ticker, direction, status(OPEN/CLOSED), entry/exit price+ts, pnl, exit_reason | → trader_decisions |
| `positions` | ticker(UNIQUE), entry_price, shares, stop_price, target_exit_date | → trades |
| `portfolio_snapshots` | total_value, cash, invested, drawdown_pct, realized/unrealized_pnl, commission_paid | — |
| `prompt_versions` | agent, version(UNIQUE), is_active | — |
| `system_health` | claude/alpaca/yfinance_ok, data_fresh, kill_switch_on | — |
| `pending_trades` | ticker, direction, shares, status(pending), expires_at, conviction, confidence | → trader_decisions |
| `llm_response_cache` | cache_key(UNIQUE, indexed), agent, prompt_version, raw_response | — |

---

## db.py Public Functions (29 total)

### Core insert/query (Steps 2-14)
```python
def init_db(db_path: Path) -> None: ...
def insert_agent_call(...) -> int: ...
def insert_agent_signal(...) -> int: ...
def insert_researcher_output(...) -> int: ...
def insert_trader_decision(...) -> int: ...
def open_trade(...) -> int: ...
def close_trade(trade_id, exit_price, exit_reason) -> None: ...
def get_open_positions() -> list[dict]: ...
def get_trade_history(ticker=None, limit=100) -> list[dict]: ...
def get_agent_performance(agent, prompt_version=None) -> dict: ...
def insert_portfolio_snapshot(...) -> None: ...
def insert_health_check(...) -> None: ...
def estimate_cost(model, input_tokens, output_tokens) -> float: ...
```

### Pending trades (Step 15a)
```python
def insert_pending_trade(...) -> int: ...
def get_pending_trades() -> list[dict]: ...
def approve_pending_trade(trade_id) -> None: ...
def reject_pending_trade(trade_id, reason=None) -> None: ...
def expire_stale_pending_trades() -> None: ...
def get_pending_trade_by_id(trade_id) -> dict | None: ...
```

### Dashboard queries (Step 15b)
```python
def get_today_signals(trade_date=None) -> list[dict]: ...
def get_ticker_detail(ticker, trade_date=None) -> dict: ...
def get_cost_summary() -> dict: ...
def get_latest_health_check() -> dict | None: ...
def get_latest_snapshot(*, db_path=None) -> dict | None: ...  # most recent portfolio_snapshots row
```

### Parse failure tracking (Step 17)
```python
def update_agent_call_parse_status(agent_call_id, parse_failed) -> None: ...
def get_parse_failure_rate(*, db_path=None) -> dict: ...
```

### Cache (Step 16.5)
```python
def get_cached_response(cache_key) -> dict | None: ...
def insert_cached_response(cache_key, agent, prompt_version,
                           ticker, trade_date, model,
                           raw_response, input_tokens,
                           output_tokens) -> None: ...
```

---

## JSON Black Box Log Format (logs/YYYY-MM-DD.json)

Append-only list of entries. One entry per LLM call.
Cache hits also logged with `cost_usd: 0.0` and `from_cache: true`.

```json
[
  {
    "ts": "2024-03-15T09:22:14.332Z",
    "agent": "news_analyst",
    "model": "claude-haiku-4-5-20251001",
    "prompt_version": "news_analyst_v1",
    "ticker": "AAPL",
    "trade_date": "2024-03-15",
    "latency_ms": 843,
    "input_tokens": 412,
    "output_tokens": 187,
    "cost_usd": 0.0008,
    "raw_prompt": "...full prompt text...",
    "raw_response": "...full response text..."
  }
]
```

## Cost Estimation
```python
COST_PER_1K_INPUT = {
    "claude-haiku-4-5-20251001": 0.00025,
    "claude-sonnet-4-6": 0.003,
    "gemini-2.0-flash": 0.0,
    "gemini-2.5-flash": 0.00015,
    "gemini-2.5-pro": 0.00125,
    "gemini-1.5-flash": 0.0,
    "gemini-1.5-pro": 0.0,
}
COST_PER_1K_OUTPUT = {
    "claude-haiku-4-5-20251001": 0.00125,
    "claude-sonnet-4-6": 0.015,
    "gemini-2.0-flash": 0.0,
    "gemini-2.5-flash": 0.00060,
    "gemini-2.5-pro": 0.01000,
    "gemini-1.5-flash": 0.0,
    "gemini-1.5-pro": 0.0,
}
```
Daily cost cap: $5.00 (configurable via `alerts.max_daily_api_cost_usd`).
