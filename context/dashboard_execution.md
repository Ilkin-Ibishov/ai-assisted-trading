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
- Stored in config.yaml: `dashboard.auto_trade: false`

### FastAPI routes (dashboard/main.py)
```python
GET  /api/universe          # today's signals for all 20 tickers
GET  /api/ticker/{ticker}   # full detail for one ticker
GET  /api/pending           # trades awaiting approval
POST /api/approve/{trade_id}  # approve a pending trade → execute
POST /api/reject/{trade_id}   # reject with optional reason
GET  /api/positions         # open positions
GET  /api/history           # trade history
GET  /api/health            # system health + kill switch status
GET  /api/costs             # API spend summary (today, week)
POST /api/health/reset-kill-switch  # requires {confirmed: true} body
GET  /                      # serves static/index.html
```

### Frontend (dashboard/static/index.html)
- Single HTML file, Tailwind CSS via CDN, Chart.js via CDN
- Vanilla JavaScript fetch() calls, SPA navigation (no page reloads)
- Dark theme (trading terminal aesthetic)
- Kill switch: full-width red banner when active
- Auto-refresh: Universe and Positions every 60s
- Pending trades: live expiry countdown, double-click prevention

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

### Key executor functions
```python
submit_for_approval(decision, risk_result, ticker) -> int   # returns pending_trade_id
execute_approved_trade(trade_id) -> OrderResult | None
execute_auto_trade(decision, risk_result, ticker) -> OrderResult | None
get_current_prices(tickers) -> dict[str, float]
```

---

## Scheduler (scheduler/scheduler.py)

### Three jobs
1. **Health check** — 09:15 ET daily. Probes Claude API, Alpaca broker,
   yfinance, data freshness. Writes to `system_health` table.
2. **Morning run** — 09:20 ET daily. Runs health check first, then
   `run_daily_pipeline(trade_date)` if all gates pass.
3. **Stop-loss monitor** — every 5 minutes during market hours (09:30-16:00 ET).
   Fetches positions, gets live prices, checks stops, closes if triggered.

### Morning run gates (abort if any fails)
- Claude API must be reachable
- Data must be fresh (parquet modified within 48h)
- Kill switch must not be active

### Schedule registration
```python
schedule.every().day.at("09:15", tz).do(run_health_check)
schedule.every().day.at("09:20", tz).do(morning_run)
schedule.every(5).minutes.do(stop_loss_monitor)
```
Loop sleeps 30s between `run_pending()` calls.
