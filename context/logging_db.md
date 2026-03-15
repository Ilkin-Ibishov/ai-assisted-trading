# CONTEXT: Logging & Database
# Load this module when working on: db/schema.sql, db/db.py, any logging
# integration in agents, or the JSON black box file writer.

## Two Parallel Systems — Always Write Both

### 1. SQLite (db/trading.db) — structured, queryable
### 2. JSON files (logs/YYYY-MM-DD.json) — forensic, immutable, never deleted

---

## SQLite Tables (11 total)

### agent_calls — every LLM API call
```sql
CREATE TABLE agent_calls (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL,
    agent         TEXT NOT NULL,
    model         TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    ticker        TEXT NOT NULL,
    trade_date    TEXT NOT NULL,
    input_tokens  INTEGER,
    output_tokens INTEGER,
    latency_ms    INTEGER,
    cost_usd      REAL,
    raw_prompt    TEXT,
    raw_response  TEXT,
    parsed_output TEXT
);
```

### agent_signals — parsed AnalystOutput per ticker per day
```sql
CREATE TABLE agent_signals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL,
    agent         TEXT NOT NULL,
    ticker        TEXT NOT NULL,
    trade_date    TEXT NOT NULL,
    signal        INTEGER NOT NULL,        -- -1 | 0 | 1
    confidence    REAL NOT NULL,
    summary       TEXT,
    key_fact      TEXT,
    reasoning     TEXT,
    prompt_version TEXT,
    agent_call_id INTEGER REFERENCES agent_calls(id)
);
```

### researcher_outputs — bull/bear theses
```sql
CREATE TABLE researcher_outputs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ts               TEXT NOT NULL,
    side             TEXT NOT NULL,        -- "bull" | "bear"
    ticker           TEXT NOT NULL,
    trade_date       TEXT NOT NULL,
    conviction       INTEGER,              -- 1-10
    thesis           TEXT,
    reasoning        TEXT,
    key_catalyst     TEXT,
    rebuttal         TEXT,
    suggested_hold_days INTEGER,
    prompt_version   TEXT,
    agent_call_id    INTEGER REFERENCES agent_calls(id)
);
```

### trader_decisions — final trader agent output
```sql
CREATE TABLE trader_decisions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT NOT NULL,
    ticker         TEXT NOT NULL,
    trade_date     TEXT NOT NULL,
    decision       TEXT NOT NULL,          -- "BUY" | "SELL" | "HOLD"
    confidence     REAL,
    primary_reason TEXT,
    hold_days      INTEGER,
    reasoning      TEXT,
    market_regime  TEXT,
    bull_conviction INTEGER,
    bear_conviction INTEGER,
    prompt_version TEXT,
    agent_call_id  INTEGER REFERENCES agent_calls(id)
);
```

### trades — every order placed and closed
```sql
CREATE TABLE trades (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker            TEXT NOT NULL,
    direction         TEXT NOT NULL,       -- "BUY" | "SELL"
    status            TEXT NOT NULL,       -- "OPEN" | "CLOSED"
    entry_ts          TEXT,
    exit_ts           TEXT,
    entry_price       REAL,
    exit_price        REAL,
    shares            REAL,
    pnl_usd           REAL,
    pnl_pct           REAL,
    exit_reason       TEXT,
    hold_days_target  INTEGER,
    trader_decision_id INTEGER REFERENCES trader_decisions(id),
    alpaca_order_id   TEXT
);
```

### positions — currently open positions
```sql
CREATE TABLE positions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker       TEXT NOT NULL UNIQUE,
    entry_ts     TEXT,
    entry_price  REAL,
    shares       REAL,
    stop_price   REAL,
    target_exit_date TEXT,
    trade_id     INTEGER REFERENCES trades(id)
);
```

### portfolio_snapshots — end-of-day portfolio state
```sql
CREATE TABLE portfolio_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT NOT NULL,
    total_value_usd REAL,
    cash_usd        REAL,
    invested_usd    REAL,
    drawdown_pct    REAL,
    open_positions  INTEGER
);
```

### prompt_versions — registry of all prompt versions
```sql
CREATE TABLE prompt_versions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent       TEXT NOT NULL,
    version     TEXT NOT NULL UNIQUE,
    created_ts  TEXT NOT NULL,
    notes       TEXT,
    is_active   INTEGER DEFAULT 1
);
```

### system_health — daily health check results
```sql
CREATE TABLE system_health (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT NOT NULL,
    claude_api_ok  INTEGER,
    alpaca_api_ok  INTEGER,
    yfinance_ok    INTEGER,
    data_fresh     INTEGER,
    kill_switch_on INTEGER,
    notes          TEXT
);
```

### pending_trades — trades awaiting dashboard approval (added Step 15a)
```sql
CREATE TABLE pending_trades (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                  TEXT NOT NULL,
    ticker              TEXT NOT NULL,
    direction           TEXT NOT NULL,
    suggested_shares    INTEGER,
    suggested_price     REAL,
    conviction          INTEGER,
    confidence          REAL,
    primary_reason      TEXT,
    hold_days           INTEGER,
    status              TEXT DEFAULT 'pending',
    expires_at          TEXT NOT NULL,
    trader_decision_id  INTEGER REFERENCES trader_decisions(id),
    approved_ts         TEXT,
    rejected_ts         TEXT,
    rejection_reason    TEXT
);
```

### llm_response_cache — cached LLM responses for backtest replay (added Step 16.5)
```sql
CREATE TABLE llm_response_cache (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_key      TEXT NOT NULL UNIQUE,
    agent          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    ticker         TEXT NOT NULL,
    trade_date     TEXT NOT NULL,
    model          TEXT NOT NULL,
    raw_response   TEXT NOT NULL,
    input_tokens   INTEGER,
    output_tokens  INTEGER,
    created_ts     TEXT NOT NULL
);
CREATE INDEX idx_cache_key ON llm_response_cache(cache_key);
```

---

## db.py Public Functions (21 total)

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
