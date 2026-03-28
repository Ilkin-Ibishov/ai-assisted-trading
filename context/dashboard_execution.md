# CONTEXT: Dashboard & Execution
# Load this module when working on: dashboard/main.py, dashboard/static/index.html,
# execution/ (any broker or executor file), or scheduler/scheduler.py.

---

## Dashboard (FastAPI + single HTML file)

### Implemented views (7 total)
1. Universe overview — 20 tickers, today's signal, confidence score
2. Ticker detail — full agent reasoning, bull/bear theses, trader decision
3. Pending trades — BUY/SELL suggestions with Approve / Reject buttons
4. Positions — open positions, entry price, live P&L, stop level, days held
5. Trade history — closed trades with P&L
6. System health — API status, last run time, kill switch status, today's API cost
7. API costs — today/weekly spend with progress bar vs daily budget

### Mode toggle
- Manual approval (default, always start here)
- Fully automated (only enable after 50+ validated paper trades)
- Stored in config.yaml: `dashboard.auto_trade` — when **true**, `process_single_ticker` calls `execute_auto_trade()` (Alpaca paper/live per `execution.broker`); no dashboard approval step. Finnhub is **news only** (`data.news_provider`); it does **not** replace Alpaca for orders. Use `ALPACA_API_KEY` / `ALPACA_SECRET_KEY` in `.env` for the broker.

### FastAPI routes (dashboard/main.py)
```python
# Liveness / deployment
GET  /health                   # lightweight 200 OK probe (Railway healthcheck)

# Data & signals
GET  /api/universe             # today's signals for all 20 tickers
GET  /api/ticker/{ticker}      # full detail for one ticker
GET  /api/portfolio            # latest portfolio snapshot (get_latest_snapshot)

# Trade lifecycle
GET  /api/pending              # trades awaiting approval
POST /api/approve/{trade_id}   # approve a pending trade → execute
POST /api/reject/{trade_id}    # reject with optional reason
GET  /api/positions            # open positions
GET  /api/history              # trade history

# Operations
GET  /api/health               # system health + kill switch status
GET  /api/costs                # API spend summary (today, week)
GET  /api/scheduler/status     # {"alive": bool, "jobs": [...]}
GET  /api/logs                 # tail-read daily JSON log (params: date, lines)
POST /api/health/reset-kill-switch  # requires {confirmed: true} body
POST /api/telegram/test        # send test alert via Telegram bot

# Backtest (async via BackgroundTasks)
POST /api/backtest/run         # start backtest (mutex — 409 if already running)
GET  /api/backtest/status      # {"running": bool, "result": dict|null, "error": str|null}

# Frontend
GET  /                         # serves static/index.html
```

### BacktestRequest (Pydantic model)
```python
class BacktestRequest(BaseModel):
    split: str = "validate"
    starting_capital: float = 2000.0
    tickers: list[str] | None = None
    start_date: str | None = None
    end_date: str | None = None
    long_only: bool | None = None
```

### Backtest mutex
`_backtest_status = {"running": False, "result": None, "error": None}` — module-level dict.
`POST /api/backtest/run` returns 409 if `running` is True. Background task sets result/error on completion.

### Startup event
```python
@app.on_event("startup")
def on_startup() -> None:
    init_db()
    if os.environ.get("DISABLE_SCHEDULER") != "1":
        _scheduler_thread = start_scheduler_thread()
```
- `DISABLE_SCHEDULER=1` env var prevents scheduler from launching (used in tests).
- `init_db()` ensures DB exists before any request.

### Frontend (dashboard/static/index.html)
- Single HTML file, Tailwind CSS via CDN, Chart.js via CDN
- Vanilla JavaScript fetch() calls, SPA navigation (no page reloads)
- Dark theme (trading terminal aesthetic)
- Kill switch: full-width red banner when active
- Auto-refresh: Universe and Positions every 60s
- Pending trades: live expiry countdown, double-click prevention
- Portfolio summary: 4-card row (Total Value, Cash, Unrealized P&L, Drawdown) in Positions view
- Scheduler status panel in Health view (alive indicator + job list)
- Backtest panel: form (split, capital, tickers), polls status every 5s, shows 8 metric cards
- Log viewer: date picker, line count selector, auto-refresh every 10s, parsed JSON display

---

## Broker Abstraction (execution/)

All broker interactions go through `execution/executor.py` only.
The orchestrator and dashboard call executor functions.
They never call broker methods directly.
They never import alpaca-py.

### File responsibilities
| File | Role |
|------|------|
| `base_broker.py` | `OrderResult` dataclass + `BaseBroker` ABC (5 abstract methods) |
| `alpaca_broker.py` | ALL alpaca-py imports live here ONLY |
| `ibkr_broker.py` | Stub — `NotImplementedError` (implement in Step 26) |
| `broker_factory.py` | `get_broker()` reads config, lazy imports, returns instance |
| `executor.py` | Safety checks + pending trade lifecycle |

### Critical rule
No file outside `execution/alpaca_broker.py` may import alpaca-py.

### To switch from Alpaca to IBKR
1. Add IBKR credentials to `.env`
2. Set `execution.broker: ibkr` in `config.yaml`
3. Implement `execution/ibkr_broker.py`
4. Zero changes required anywhere else

---

## Execution Layer (execution/executor.py)

### Pending trade lifecycle
```
submit_for_approval()  →  status: pending  →  dashboard approve/reject
                                           →  auto-expire after 30 min
approve  →  execute_approved_trade()  →  5 safety checks  →  broker.place_market_order()
```

### 5 safety checks (execute in order, abort on first failure)
1. Trade exists and is in 'approved' state
2. Trade has not expired (expires_at > now)
3. Kill switch is not active (DB check)
4. Market is open (broker.is_market_open())
5. No duplicate position in same direction (broker.get_open_positions())

### Fill confirmation (`execute_approved_trade` / `execute_auto_trade`)
- **Alpaca:** `AlpacaBroker.place_market_order` calls `submit_order`, then if `filled_avg_price` is missing it **polls** `get_order_by_id` until `FILLED` / `DONE_FOR_DAY` with fill data, a terminal reject (`canceled`, `expired`, `rejected`, …), or `execution.order_fill_poll_timeout_sec` in config. Then returns `OrderResult` with real fill price when successful.
- **Executor:** Still **does not** call `open_trade()` unless `OrderResult.filled_price` is set (covers non-Alpaca brokers and edge failures). On missing fill after broker return: `success=False`, WARNING alert.

### Daily pipeline (`run_daily_pipeline`)
- After **each** universe ticker: `get_open_positions()` is re-read and `portfolio.open_positions` synced so the next ticker’s risk step sees new DB positions.
- After a confirmed auto-trade fill (`trade_execution.success` and `filled_price` set): in-memory `portfolio.cash` / `portfolio.invested` are updated for sequential **max exposure** checks same day. Still an approximation vs true broker equity — see `TECHNICAL_DEBT.md` [M-19].

### Key executor functions
```python
submit_for_approval(decision, risk_result, ticker) -> int   # returns pending_trade_id
execute_approved_trade(trade_id) -> OrderResult | None
execute_auto_trade(decision, risk_result, ticker) -> OrderResult | None
get_current_prices(tickers) -> dict[str, float]
```

---

## Scheduler (scheduler/scheduler.py)

### Thread wrapper (`start_scheduler_thread()`)
Launches `start_scheduler()` in a daemon thread named `"trading-scheduler"`.
Crash wrapper catches exceptions, sends Telegram alert, then re-raises.
Called from FastAPI startup event (unless `DISABLE_SCHEDULER=1`).

### Three jobs
1. **Health check** — 09:15 ET daily. Probes Claude API, Alpaca broker,
   yfinance, data freshness. Writes to `system_health` table.
2. **Morning run** — 09:20 ET daily. Runs health check first, then
   `run_daily_pipeline(trade_date)` if all gates pass.
3. **Stop-loss monitor** — every 5 minutes during market hours (09:30-16:00 ET).
   Fetches positions, gets live prices, checks stops, closes if triggered.

### Morning run gates (abort if any fails)
- Claude API must be reachable
- Data must be fresh (any `*.parquet` under `$DATA_DIR/ohlcv` modified within 48h; Railway: `DATA_DIR=/data/data` from `start.sh`, same as pipeline cache)
- Kill switch must not be active

### Schedule registration
```python
schedule.every().day.at("09:15", tz).do(run_health_check)
schedule.every().day.at("09:20", tz).do(morning_run)
schedule.every(5).minutes.do(stop_loss_monitor)
```
Loop sleeps 30s between `run_pending()` calls.

### Telegram alerts (utils/telegram_bot.py)
The scheduler sends alerts for key events via Telegram when `telegram.enabled: true` in config:
- Kill switch activation (morning_run abort)
- Trade opened/closed (auto_trade or stop_loss_monitor)
- Morning run start/completion
- Health check failures
- Daily P&L summary
- Parse failure rate > 2%

Configure via `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`.
Dashboard has `POST /api/telegram/test` endpoint and "Test Telegram" button.

---

## Railway Deployment

### Container architecture
Single container, single process. FastAPI serves HTTP, scheduler runs in daemon thread,
backtester runs as BackgroundTask. SQLite WAL mode on Railway Volume at `/data`.

### Volume
- Mount path: `/data` — persists DB, logs, OHLCV cache, news, fundamentals across deploys
- **Without a volume, every redeploy wipes all data (DB, backtest results, cache)**
- Volume must be created via Railway dashboard or CLI (`railway volume add -m /data`)
- **Volume is mounted at runtime, after Docker build** — any `chown` during build is overridden.
  Do NOT use `USER non-root` in Dockerfile with Railway volumes (permission denied on mkdir)

### Healthcheck rules (lessons learned — do not violate)
1. **`healthcheckTimeout` must be >= 120s** in `railway.toml`. The app imports heavy
   libraries (numpy, pandas, TA-Lib) at startup — 10s is not enough and causes flaky failures.
2. **Never block `start.sh` before `exec uvicorn`**. Any long-running work (data fetches,
   API calls, large file I/O) must happen AFTER uvicorn is serving, either in `on_startup`
   background threads or scheduler jobs.
3. **Dockerfile HEALTHCHECK needs `--start-period=60s`** to give the container time to boot.
4. The Dockerfile `HEALTHCHECK` and `railway.toml` `healthcheckTimeout` serve different
   purposes — Railway uses its own, Docker's is for local testing.

### Log level mapping
Railway classifies **stderr as "error"** severity. Python's `logging` module writes
WARNING and above to stderr by default. Rules:
- Use `log.debug()` for verbose trace output (raw LLM responses, parsed dicts)
- Use `log.info()` for expected-state messages (cache miss, no data yet)
- Use `log.warning()` only for genuinely unexpected conditions
- Use `log.error()` only for actual errors
