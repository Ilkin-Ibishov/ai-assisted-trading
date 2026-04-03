-- AI-Assisted Trading System — SQLite Schema
-- All tables use CREATE TABLE IF NOT EXISTS for idempotent init.
-- All timestamps are ISO8601 UTC strings.

CREATE TABLE IF NOT EXISTS agent_calls (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT    NOT NULL,
    agent          TEXT    NOT NULL,
    model          TEXT    NOT NULL,
    prompt_version TEXT    NOT NULL,
    ticker         TEXT    NOT NULL,
    trade_date     TEXT    NOT NULL,
    input_tokens   INTEGER,
    output_tokens  INTEGER,
    latency_ms     INTEGER,
    cost_usd       REAL,
    raw_prompt     TEXT,
    raw_response   TEXT,
    parsed_output  TEXT,
    parse_failed   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS agent_signals (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT    NOT NULL,
    agent          TEXT    NOT NULL,
    ticker         TEXT    NOT NULL,
    trade_date     TEXT    NOT NULL,
    signal         INTEGER NOT NULL,
    confidence     REAL    NOT NULL,
    summary        TEXT,
    key_fact       TEXT,
    reasoning      TEXT,
    prompt_version TEXT,
    agent_call_id  INTEGER REFERENCES agent_calls(id)
);

CREATE TABLE IF NOT EXISTS researcher_outputs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                  TEXT    NOT NULL,
    side                TEXT    NOT NULL,
    ticker              TEXT    NOT NULL,
    trade_date          TEXT    NOT NULL,
    conviction          INTEGER,
    thesis              TEXT,
    reasoning           TEXT,
    key_catalyst        TEXT,
    rebuttal            TEXT,
    suggested_hold_days INTEGER,
    prompt_version      TEXT,
    agent_call_id       INTEGER REFERENCES agent_calls(id)
);

CREATE TABLE IF NOT EXISTS trader_decisions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT    NOT NULL,
    ticker          TEXT    NOT NULL,
    trade_date      TEXT    NOT NULL,
    decision        TEXT    NOT NULL,
    confidence      REAL,
    primary_reason  TEXT,
    hold_days       INTEGER,
    reasoning       TEXT,
    market_regime   TEXT,
    bull_conviction INTEGER,
    bear_conviction INTEGER,
    prompt_version  TEXT,
    agent_call_id   INTEGER REFERENCES agent_calls(id)
);

CREATE TABLE IF NOT EXISTS trades (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker             TEXT    NOT NULL,
    direction          TEXT    NOT NULL,
    status             TEXT    NOT NULL,
    entry_ts           TEXT,
    exit_ts            TEXT,
    entry_price        REAL,
    exit_price         REAL,
    shares             REAL,
    pnl_usd            REAL,
    pnl_pct            REAL,
    exit_reason        TEXT,
    hold_days_target   INTEGER,
    trader_decision_id INTEGER REFERENCES trader_decisions(id),
    alpaca_order_id    TEXT
);

CREATE TABLE IF NOT EXISTS positions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker           TEXT    NOT NULL UNIQUE,
    entry_ts         TEXT,
    entry_price      REAL,
    shares           REAL,
    stop_price       REAL,
    target_exit_date TEXT,
    trade_id         INTEGER REFERENCES trades(id)
);

CREATE TABLE IF NOT EXISTS portfolio_snapshots (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ts               TEXT    NOT NULL,
    total_value_usd  REAL,
    cash_usd         REAL,
    invested_usd     REAL,
    drawdown_pct     REAL,
    open_positions   INTEGER,
    starting_capital REAL,
    realized_pnl     REAL,
    unrealized_pnl   REAL,
    commission_paid  REAL
);

CREATE TABLE IF NOT EXISTS prompt_versions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    agent      TEXT    NOT NULL,
    version    TEXT    NOT NULL UNIQUE,
    created_ts TEXT    NOT NULL,
    notes      TEXT,
    is_active  INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS system_health (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT    NOT NULL,
    claude_api_ok  INTEGER,
    alpaca_api_ok  INTEGER,
    yfinance_ok    INTEGER,
    data_fresh     INTEGER,
    kill_switch_on INTEGER,
    notes          TEXT
);

CREATE TABLE IF NOT EXISTS llm_response_cache (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_key      TEXT    NOT NULL UNIQUE,
    agent          TEXT    NOT NULL,
    prompt_version TEXT    NOT NULL,
    ticker         TEXT    NOT NULL,
    trade_date     TEXT    NOT NULL,
    model          TEXT    NOT NULL,
    raw_response   TEXT    NOT NULL,
    input_tokens   INTEGER,
    output_tokens  INTEGER,
    created_ts     TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_key
ON llm_response_cache(cache_key);

CREATE TABLE IF NOT EXISTS backtest_runs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    started_ts        TEXT    NOT NULL,
    finished_ts       TEXT,
    status            TEXT    NOT NULL DEFAULT 'running',
    split             TEXT    NOT NULL,
    starting_capital  REAL    NOT NULL,
    tickers           TEXT,
    start_date        TEXT,
    end_date          TEXT,
    long_only         INTEGER,
    error             TEXT
);

CREATE TABLE IF NOT EXISTS blocked_signals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date      TEXT    NOT NULL,
    ticker          TEXT    NOT NULL,
    direction       TEXT    NOT NULL,
    conviction      REAL    NOT NULL,
    block_reason    TEXT    NOT NULL,
    trader_summary  TEXT,
    bull_conviction REAL,
    bear_conviction REAL,
    created_at      TEXT    DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS pending_trades (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                  TEXT    NOT NULL,
    ticker              TEXT    NOT NULL,
    direction           TEXT    NOT NULL,
    suggested_shares    INTEGER,
    suggested_price     REAL,
    conviction          INTEGER,
    confidence          REAL,
    primary_reason      TEXT,
    hold_days           INTEGER,
    status              TEXT    DEFAULT 'pending',
    expires_at          TEXT    NOT NULL,
    trader_decision_id  INTEGER REFERENCES trader_decisions(id),
    approved_ts         TEXT,
    rejected_ts         TEXT,
    rejection_reason    TEXT
);
