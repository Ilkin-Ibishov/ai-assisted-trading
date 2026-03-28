# TECHNICAL DEBT REGISTER
# Single source of truth for all known issues, limitations, and deferred work.
# This is NOT a build order. See PROJECT_SPEC.md Section 26 for that.
#
# Item format:
#   ### [ID] Short title
#   **Status:** Open | In Progress | Resolved
#   **Discovered:** When/how
#   **Impact:** What breaks or misleads if not fixed
#   **Fix:** What needs to be done
#   **Trigger:** Condition that should prompt fixing this
#
# Last updated: 2026-03-21 (backtest analysis items M-16..M-18, L-11..L-15, D-05..D-06 added)

═══════════════════════════════════════════════════════════════════════════════
SECTION 1 — CRITICAL  (blocks live trading)
═══════════════════════════════════════════════════════════════════════════════

### [C-01] IBKR broker is a stub — live trading not possible
**Status:** Open
**Discovered:** Step 10 — broker abstraction built with Alpaca only; `ibkr_broker.py` created as placeholder
**Impact:** `execution: broker: ibkr` in config will silently fail or raise at trade time; user is in Azerbaijan where Alpaca may not be available for live accounts
**Fix:** Implement `ibkr_broker.py` using ib_insync or IBKR REST API; implement `get_account_value()`, `place_order()`, `get_positions()`
**Trigger:** Before switching `execution.broker` from `alpaca` to `ibkr`, or before any real-money trading

---

### [C-02] Paper → Live transition checklist not formally verified
**Status:** Open
**Discovered:** PROJECT_SPEC references a paper checklist; `execution.paper: true` flag exists in config but no checklist document exists
**Impact:** Could flip `paper: false` before system is safe; no gate prevents accidental live order submission
**Fix:** Create `LIVE_CHECKLIST.md` with explicit pass/fail gates (IBKR implemented, paper trading >30 days profitable, kill switch tested, position sizing verified at real capital)
**Trigger:** Before any live trading session

---

### [C-03] Kill switch has no alerting — silent activation
**Status:** In Progress
**Discovered:** Session analysis — `check_kill_switch()` logs CRITICAL but sends no external alert (email, SMS, Slack)
**Impact:** If kill switch fires overnight, system halts silently; user has no notification until manually checking logs
**Fix:** Telegram alerting implemented — `utils/telegram_bot.py` wired into scheduler (kill switch abort, stop-loss, morning run, daily summary) and executor (trade queued, executed, failed). Dashboard has `/api/telegram/test` endpoint and "Test Telegram" button.
**Trigger:** Before unattended overnight live trading
**Note:** Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` to activate (see `.env.example`).

---

### [C-04] System not production-ready for cloud deployment
**Status:** Open
**Discovered:** 2026-03-16 — planning cloud deployment for paper trading phase
**Impact:** Deploying as-is risks silent failures, security exposure, and unrecoverable crashes with no visibility. API keys in `.env` file are not safe in cloud environments.
**Fix:** (1) Scheduler as managed service (systemd/supervisor) with auto-restart; (2) dashboard authentication (HTTP basic auth minimum); (3) API keys via env vars or secrets manager, not `.env` file; (4) alerting on kill switch activation, parse failure rate >2%, and morning run failure; (5) disk space monitoring; (6) persistent storage path confirmed and mounted; (7) `GET /health` endpoint returning system status; (8) remote kill switch toggle via dashboard; (9) log rotation configured; (10) deployment runbook written.
**Trigger:** Must be fully resolved before any cloud deployment — do not deploy to a remote server until all 10 prerequisites are checked off

---

### [C-05] Missing @_with_retry on 5 critical db.py mutation functions
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; grep for `@_with_retry` vs `def` in db.py
**Impact:** `open_trade()`, `close_trade()`, `approve_pending_trade()`, `reject_pending_trade()`, `expire_stale_pending_trades()` have no retry on database lock. In WAL mode with concurrent writes (dashboard + scheduler + pipeline), a lock causes silent failure — trades not opened, positions not closed, approvals lost.
**Fix:** Add `@_with_retry(max_retries=5, base_delay=0.5)` decorator to all 5 functions, matching the pattern used by `insert_agent_call()` and other insert functions
**Trigger:** Before paper trading deployment.

---

### [C-06] Insert failure return values ignored in orchestrator
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; orchestrator.py lines 327, 379, 398, 419
**Impact:** `insert_agent_signal()`, `insert_researcher_output()`, `insert_trader_decision()` return `-1` on failure (from `@_with_retry` fallback). Orchestrator never checks these return values. If DB is locked during a pipeline run, signals/decisions are silently lost with no warning.
**Fix:** Check return value of each insert call; if `-1`, log a WARNING with ticker/trade_date/agent so the gap is visible in logs
**Trigger:** Before paper trading deployment.

---

═══════════════════════════════════════════════════════════════════════════════
SECTION 2 — HIGH  (degrades backtest reliability)
═══════════════════════════════════════════════════════════════════════════════

### [H-01] Survivorship bias — universe selected with hindsight
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24; context/known_limitations.md
**Impact:** All 20 tickers are 2026 large-caps that survived. Stocks that were in the S&P 500 during 2018–2023 but later dropped/delisted are excluded. Backtest Sharpe and returns are inflated.
**Fix:** Use point-in-time S&P 500 constituency data (Compustat, CRSP, or historical SPY holdings)
**Trigger:** Before treating any backtest metric as ground truth; required before Step 28

---

### [H-02] Fundamentals lookahead bias — yfinance.info returns today's ratios
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24; context/known_limitations.md
**Impact:** `yfinance.info` returns current (2026) P/E, FCF, revenue growth when called during a 2022 backtest. The fundamentals analyst has access to future knowledge. Any backtest win rate attributable to fundamentals signals is invalid.
**Fix:** Rebuild fundamentals agent using SEC EDGAR historical filings (10-K, 10-Q) with point-in-time dates
**Trigger:** Before trusting fundamentals signals; required before Step 27 (SEC EDGAR integration)

---

### [H-03] Gemini vs Claude systematic decision divergence
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24; context/known_limitations.md
**Impact:** Backtest runs with `gemini-2.5-flash`; live runs with `claude-sonnet-4-6`. These models make systematically different decisions on identical inputs. A backtest Sharpe of 1.2 does not predict Claude live performance.
**Fix:** Run a parallel backtest with Claude models on a small window to measure divergence; use technical-only signals (deterministic) as primary reliability measure
**Trigger:** Before using backtest metrics to calibrate live trading parameters

---

### [H-04] SPY/VIX not in OHLCV cache — market regime always NEUTRAL in backtest
**Status:** Resolved
**Discovered:** 2026-03-16 — backtest run emitted `[WARNING] load_ohlcv: no cache for SPY` on every day; `compute_market_regime()` returns "NEUTRAL" for the entire backtest window
**Impact:** Researcher and trader prompts always receive `regime="NEUTRAL"`. BULL/BEAR regime adjustments never apply. System is regime-blind during all backtests.
**Fix:** Fetch and cache SPY and ^VIX OHLCV parquet files alongside universe tickers; add both to the data population script
**Trigger:** Before running any backtest where regime context is expected to influence decisions; immediately actionable

---

### [H-05] News agent is always neutral in backtest — no historical news data
**Status:** In Progress
**Discovered:** PROJECT_SPEC Section 24; context/known_limitations.md — Alpaca News free tier covers only ~2 years back; during backtest the news agent receives no articles and defaults to `signal=0`
**Impact:** News analyst contributes zero signal in backtest. Three-analyst consensus is effectively two-analyst. Any news-driven alpha cannot be validated.
**Fix:** Finnhub Company News API integrated (free tier, 60 calls/min). Covers ~1 year of historical news. For backtest periods within the last year, news agent now receives real articles. Periods older than ~1 year still default to `signal=0`.
**Note (2026-03-21):** News layer audit found ~70-80% of Finnhub articles are irrelevant to the tagged ticker. Three quality filters added to `pipeline/pipeline.py`: empty summary removal, ticker relevance check (headline + summary), near-duplicate dedup. Reduces AAPL from 10→2-3 articles, NVDA 10→3. **Known limitation:** JPM conference hosting mentions still pass relevance filter ("J.P. Morgan" in headline for other companies' conference announcements).
**Trigger:** Before any backtest period older than ~1 year back from today; before claiming news signals add value for historical periods

---

### [H-06] Position sizing breaks below ~$6,000 capital
**Status:** Open
**Discovered:** 2026-03-16 — analysis of `--capital 2000` run; `calculate_shares()` uses `max(1, int(dollar_size / price))` which silently overrides conviction tiers for expensive stocks
**Impact:** At $2,000 capital with MSFT at ~$295: budget is $80 but 1 share costs $295 (3.7× over). Conviction tiers (4%/2%/1%) become meaningless. `max_position_pct` is bypassed by the floor. Results do not reflect the configured risk model.
**Fix:** (a) Add a minimum capital guard that warns if `capital < min_viable_capital` computed from stock prices, or (b) change `max(1, ...)` to `max(0, ...)` and skip trades where 1 share exceeds 2× the sizing budget
**Trigger:** Any backtest with `--capital` below $6,000; before interpreting sizing-dependent metrics
**Immediate workaround:** Use `--capital 6000` for the next run.
**Note:** The Jan–Mar 2022 backtest used `--capital 2000` — all trades are 1 share regardless of conviction tier. Results show trade direction quality but not position sizing behavior.

---

### [H-07] Positions table INSERT OR REPLACE can orphan open trades
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; `open_trade()` in db.py uses `INSERT OR REPLACE INTO positions`
**Impact:** `positions` has `ticker TEXT UNIQUE`. If a second trade opens for the same ticker, the old position row is silently replaced — but the old `trades` row keeps `status='OPEN'`. Result: 1 position, 2 "open" trades in the `trades` table. `get_open_positions()` returns 1 row but `trades` shows 2 with `status='OPEN'`.
**Fix:** Before `INSERT OR REPLACE`, check if an existing position exists for that ticker; if so, close the old trade first or raise an error. Alternatively, add a pre-check in `evaluate_trade()` that rejects opening a duplicate ticker.
**Trigger:** Before unattended overnight trading.

---

### [H-08] Auto-trade bypasses pending_trades audit trail
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; `execute_auto_trade()` in executor.py
**Impact:** When `auto_trade` is enabled, executor calls the broker and `open_trade()` directly without creating a `pending_trades` row. No paper trail exists for auto-executed trades — they appear in `trades` but not in `pending_trades`. Cannot reconstruct approval/rejection history.
**Fix:** Insert a `pending_trades` row with `status='auto_approved'` (new status) before executing auto-trades, preserving the audit trail
**Trigger:** Before unattended overnight trading.

---

═══════════════════════════════════════════════════════════════════════════════
SECTION 3 — MEDIUM  (reduces system quality)
═══════════════════════════════════════════════════════════════════════════════

### [M-01] NYSE holiday calendar not implemented
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24; `pd.bdate_range` used in `generate_trading_days()` in `backtest/backtester.py`
**Impact:** Backtester processes Christmas, Thanksgiving, MLK Day, etc. as trading days. Pipeline runs on holidays. Data may be stale. Scheduler may fire on market-closed days.
**Fix:** Replace `pd.bdate_range` with `exchange_calendars.get_calendar("XNYS").sessions_in_range()` or `pandas_market_calendars`; add to `requirements.txt`
**Trigger:** Before unattended scheduler operation; before any backtest where holiday artifacts could skew results

---

### [M-02] No sector concentration limit — correlated drawdown risk
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24; `risk/risk_manager.md`
**Impact:** 30% max exposure assumes independent movements. In a sector rout (e.g. all held positions are tech), all fall simultaneously. True portfolio risk exceeds what the rules suggest.
**Fix:** Add `max_positions_per_sector: 2` to `config.yaml` `risk:` section; implement sector lookup in `evaluate_trade()` using a static ticker→sector map in config
**Trigger:** Before live trading at capital > $10,000; before claiming risk rules adequately limit drawdown

---

### [M-03] API cost is 10% monthly drag at $2,000 capital
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24 — ~$0.96/day live Claude calls × 30 = ~$20/month
**Impact:** A portfolio earning 2% monthly return nets 0% after API costs at $2,000. System is not economically viable below ~$5,000–$10,000.
**Fix:** (a) Neutral signal gate — if all 3 analysts return `signal=0`, skip researcher + trader calls (saves 3 calls/ticker/day); (b) reduce live universe to 10 tickers; (c) add `--dry-run` cost check as a pre-flight habit
**Trigger:** Before claiming system is profitable; before any capital commitment decision

---

### [M-04] SQLite not safe for concurrent writes
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24; `context/logging_db.md`
**Impact:** Scheduler and dashboard writing simultaneously can block. WAL mode reduces but doesn't eliminate contention. Not safe for multi-process or cloud deployment.
**Fix:** Migrate to PostgreSQL or add a write-queue abstraction
**Trigger:** Before cloud/multi-process deployment; not blocking for single-process local use

---

### [M-10] Gemini indefinite TCP stall — RESOLVED (2026-03-17)
**Status:** Resolved
**Discovered:** 2026-03-17 — 6-hour backtest hang diagnosed via `agent_calls` timestamp gap analysis; single stalled call (NVDA bear_researcher, 2022-01-18) with no DB entry confirmed the hang was invisible to latency logging
**Impact:** `genai.Client()` default `http_options=None` → `timeout=None` (unlimited). One dropped TCP connection stalled the entire backtest process for 5.94 hours without any error or retry.
**Fix:** `GEMINI_HTTP_TIMEOUT_MS = int(os.getenv("GEMINI_HTTP_TIMEOUT_SEC", "120")) * 1000` passed as `types.HttpOptions(timeout=...)` to `genai.Client()`. Timeout exceptions caught by new `_is_timeout()` method, logged as WARNING, return empty result immediately (no 60s retry). `_is_rate_limit()` tightened from broad `"rate" in msg` to explicit phrase list.

---

### [M-05] Gemini model deprecation risk
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24 — `gemini-2.0-flash` deprecated and returns 404 for new API keys as of early 2026; `gemini-2.5-flash` is current successor
**Impact:** If `gemini-2.5-flash` is deprecated without notice, all backtest runs fail. Model strings are in `config.yaml` only (correctly), so fix is one line.
**Fix:** Monitor https://ai.google.dev/gemini-api/docs/models; check availability before each new project phase
**Trigger:** Before starting any multi-day backtest run; whenever Google announces model changes

---

### [M-06] Ground truth evaluation harness not yet built
**Status:** Open
**Discovered:** CURRENT_TASK.md — Step 18 pending
**Impact:** Cannot measure whether LLM signals beat a random baseline on forward returns. Backtest P&L conflates signal quality with position sizing and timing.
**Fix:** Build `evaluation/ground_truth_eval.py` scoring each `trader_decisions` row against N-day forward returns from OHLCV data
**Trigger:** After accumulating 30+ trades from a full backtest; required before any claim about signal quality

---

### [M-07] Signal quality calibration not built
**Status:** Open
**Discovered:** Referenced in user roadmap as Step 24
**Impact:** Confidence scores (0.0–1.0) are uncalibrated. A confidence of 0.65 does not correspond to 65% correct. Conviction-based position sizing may be miscalibrated.
**Fix:** Build calibration curves: bin confidence scores, measure empirical accuracy per bin, plot reliability diagram
**Trigger:** After 50+ scored predictions exist in the DB; before using confidence scores to size positions

---

### [M-08] JSON repair heuristic produces incomplete audit trail
**Status:** Open
**Discovered:** Session code review — `_parse_json()` in `agents/base.py` appends `}` characters to salvage truncated responses
**Impact:** Repaired responses may have truncated `reasoning` fields. The `agent_calls` table stores the repaired (incomplete) text as if it were the full response. Audit trail is silently degraded.
**Fix:** When repair fires, set `parse_failed=True` on the `agent_calls` row and log a WARNING with ticker and date; store original raw response separately
**Trigger:** Any time `get_parse_failure_rate()` returns > 2% in a backtest run

---

### [M-12] trades.trader_decision_id always NULL — audit link broken
**Status:** Resolved (2026-03-19)
**Discovered:** 2026-03-18 — DB analysis of Jan–Mar backtest; all trade records have
  `trader_decision_id=NULL`; the FK to `trader_decisions` is never written
**Impact:** Cannot trace any executed trade back to the LLM decision that generated it.
**Fix:** (1) `orchestrator.py`: added `result["trader_decision_id"] = trader_decision_id` after `_log_trader_decision()`. (2) `backtester.py`: extracted `trader_decision_id` from pipeline result, added kwarg to `_open_position()`, passed to `db.open_trade()`. Test: `test_trader_decision_id_propagated` verifies non-NULL FK.

---

### [M-13] Earnings proximity check uses yfinance live dates — lookahead in backtest
**Status:** Open
**Discovered:** 2026-03-19 — code review of `fundamentals_analyst._check_earnings_proximity()`; calls `yf.Ticker(ticker).get_earnings_dates(limit=12)` which returns future/recent earnings from today (2026), not from the trade_date
**Impact:** During backtests, the earnings proximity flag reflects 2026 earnings dates, not point-in-time dates for the backtest period. May suppress sizing on dates where no earnings were near, or miss genuine proximity.
**Fix:** Build a static earnings calendar from SEC EDGAR 8-K filings or a historical earnings database; cache per-ticker as `data/earnings/{ticker}.json`
**Trigger:** Before trusting earnings proximity in backtest; related to H-02

---

### [M-14] Orchestrator portfolio snapshots missing 4 columns
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; `insert_portfolio_snapshot()` call in orchestrator.py line 327
**Impact:** Live-mode snapshots (from orchestrator) pass only `total_value`, `cash`, `invested`, `drawdown_pct`, `open_positions`. The columns `starting_capital`, `realized_pnl`, `unrealized_pnl`, `commission_paid` are always NULL for live runs. Backtester fills all 8 — so live vs backtest snapshots have inconsistent completeness.
**Fix:** Thread `starting_capital` from config and accumulate `realized_pnl`/`unrealized_pnl`/`commission_paid` in orchestrator's portfolio state; pass all 8 fields
**Trigger:** Before using portfolio_snapshots for live performance reporting

---

### [M-15] No scheduler job execution logging
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; scheduler.py runs morning pipeline, health checks, stop-loss monitor but never logs when each job started/finished
**Impact:** Cannot audit when jobs ran, how long they took, or whether they completed. Only health check results are stored. If a morning run silently skips, there is no DB record.
**Fix:** Add a `job_runs` table (or reuse `system_health`) to log job_name, started_ts, finished_ts, status (success/error), error_message for each scheduled job execution
**Trigger:** Before relying on scheduler for unattended operation

---

### [M-09] Dashboard has no export capability for remote analysis
**Status:** Open
**Discovered:** 2026-03-16 — needed for remote analysis workflow
**Impact:** No easy way to share system state for external review. Currently requires manual DB upload which is fragile and exposes the full database.
**Fix:** Add `GET /api/export` endpoint to `dashboard/main.py` that generates a ZIP containing: `summary.json`, `trades.csv`, `agent_decisions.csv`, `agent_signals.csv`, `parse_failures.csv`, `portfolio_curve.csv`, last 30 days of JSON logs. Add export button to `dashboard/static/index.html`.
**Trigger:** Before cloud deployment; before sharing backtest results with remote collaborators

---

### [M-16] No per-ticker trade cooldown — system re-enters immediately after losses
**Status:** Open
**Discovered:** 2026-03-21 — Q3 backtest analysis; MSFT lost 3 consecutive trades in Aug 2025 (-$4.33, -$17.29, -$6.03) with no mechanism to pause
**Impact:** `evaluate_trade()` only checks if a ticker is currently held (duplicate guard), not whether it recently lost. Once a position closes, the ticker is immediately re-eligible next day. Leads to loss streaks on mean-reverting tickers.
**Fix:** Add `min_days_between_trades_same_ticker` config key (suggest 5). In `evaluate_trade()`, accept a `recent_trades` parameter and reject if the same ticker had a losing trade within the cooldown window. Backtester must pass trade history.
**Trigger:** Before live trading; after accumulating 50+ trades to validate cooldown impact

---

### [M-17] Commission model overstates real costs — 0.5% per side vs commission-free broker
**Status:** Open
**Discovered:** 2026-03-21 — Q3 backtest analysis; commission consumed 96% of gross P&L ($77.09 on $80.08 gross)
**Impact:** `backtest.commission: 0.005` charges 0.5% per side (1% round-trip). Alpaca paper trading is commission-free; IBKR charges ~$0.005/share (~0.002% on a $300 stock). The rate is ~100× IBKR's actual commission. Backtest P&L is pessimistic and not comparable to paper trading results. At 1-share positions, commission dominates signal quality in metrics.
**Fix:** (a) Rename config key to `slippage_and_commission` and document it as a combined slippage+spread+commission estimate; (b) add a separate `commission_per_share` option for realistic broker modeling; (c) consider reducing to 0.001–0.002 for Alpaca or splitting into `commission_pct` + `slippage_pct`
**Trigger:** Before comparing backtest results to paper trading P&L; before any capital allocation decisions based on backtest returns

---

### [M-18] Neutral-gate HOLDs produce no DB audit trail
**Status:** Open
**Discovered:** 2026-03-21 — Q3 backtest analysis; orchestrator.py lines 168-182 return early without calling `_log_trader_decision()`
**Impact:** When all 3 analysts return signal=0, the neutral gate fires and the function returns without writing any `trader_decisions` row. These decisions are completely invisible in the DB — cannot count them, compute forward returns, or audit whether the gate is correctly blocking. `trader_eval.py` cannot evaluate gate quality because there is no data.
**Fix:** Insert a synthetic `trader_decisions` row with `decision='HOLD'`, `reasoning='Neutral signal gate activated'`, `confidence=0.0` when the gate fires. This preserves the audit trail without changing system behavior.
**Trigger:** Before running any evaluation that needs to assess neutral-gate effectiveness

---

### [M-19] In-memory portfolio in `run_daily_pipeline` is not broker-ground-truth
**Status:** Open
**Discovered:** 2026-03-28 — audit: sequential `PortfolioState` updates after fills approximate cash/invested for exposure math; `_DEFAULT_PORTFOLIO` when `portfolio=None` ignores live Alpaca equity.
**Impact:** Same-day risk sizing can still drift from real balances; multi-leg or external manual trades desync until restart or explicit reconcile.
**Fix:** Optionally rebuild `PortfolioState` from broker `get_account_value()` + open positions at start of each morning run (or each ticker); document delta vs DB.
**Trigger:** Before live trading at size; if paper PnL diverges from dashboard risk expectations

---

═══════════════════════════════════════════════════════════════════════════════
SECTION 4 — LOW  (polish and future improvements)
═══════════════════════════════════════════════════════════════════════════════

### [L-01] Prompt inputs use raw dict keys instead of human-readable labels
**Status:** Open
**Discovered:** Session code review — indicators passed to agents as `price_change_pct`, `rsi_14`, `volume_ratio` rather than "Price Change (%)", "RSI (14-period)", "Volume vs 20d Avg"
**Impact:** LLM may misinterpret ambiguous key names. Minor signal quality reduction.
**Fix:** Add an `INDICATOR_LABELS` mapping in `config/loader.py` and format prompt inputs through it
**Trigger:** During prompt quality improvement pass; low priority

---

### [L-02] Test data isolation (2024) not enforced programmatically
**Status:** Open
**Discovered:** Session analysis — 2024 data is present in parquet files but nothing prevents `--split test` from being run accidentally
**Impact:** Test set contamination; once seen, 2024 data cannot be used for final honest evaluation
**Fix:** Add a runtime guard in `run_backtest()`: if `split == "test"` and `FINAL_EVAL_LOCKED` env var is not set, raise an error with instructions
**Trigger:** Before running any evaluation that might accidentally touch 2024 data

---

### [L-03] Gemini SDK emits Python 3.17 deprecation warnings
**Status:** Open
**Discovered:** PROJECT_SPEC Section 24; pytest output — `DeprecationWarning: '_UnionGenericAlias' is deprecated`
**Impact:** Warning noise in test output and logs. Not actionable on our side.
**Fix:** Monitor google-genai SDK releases; suppress in `conftest.py` with `warnings.filterwarnings("ignore", ...)` if it becomes disruptive
**Trigger:** When SDK publishes a fix; or when warnings start cluttering CI output

---

### [L-04] `tests.md` root-level file is a dead instruction artifact
**Status:** Open
**Discovered:** 2026-03-16 — file was a one-time instruction for creating `.cursor/rules/tests-always.mdc`; already executed; superseded by `context/tests/*.md`
**Impact:** Mild confusion; minor clutter
**Fix:** Delete `tests.md` from project root
**Trigger:** Next housekeeping session

---

### [L-05] prompt_versions.version UNIQUE constraint is global, not per-agent
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; schema.sql line 117
**Impact:** `version TEXT NOT NULL UNIQUE` is globally unique. Cannot have `news_analyst` version "v1" and `technical_analyst` version "v1" simultaneously — the second INSERT fails. Table is currently empty (unimplemented) so no runtime effect yet.
**Fix:** Change constraint to `UNIQUE(agent, version)` composite key
**Trigger:** Before implementing prompt version registration (currently unbuilt)

---

### [L-06] Evaluation modules bypass db.py — direct SQL access
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; grep for `sqlite3.connect` outside db.py
**Impact:** `evaluation/baseline_eval.py` and `evaluation/trader_eval.py` call `sqlite3.connect()` and `.execute()` directly, bypassing db.py's WAL mode settings, retry logic, and connection factory. Pattern violation per architecture rules.
**Fix:** Add read-only query functions to db.py (e.g., `get_technical_signals()`, `get_trader_decisions_for_eval()`) and replace direct SQL in both evaluation files
**Trigger:** Next evaluation module refactor

---

### [L-07] No duplicate guard on agent_signals — (agent, ticker, trade_date) not unique
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; schema.sql `agent_signals` table
**Impact:** If an agent runs twice on the same ticker+date (retry, re-run, or scheduler glitch), both signal rows are inserted. `get_today_signals()` returns both. Dashboard shows duplicates, cost accounting double-counts.
**Fix:** Add `UNIQUE(agent, ticker, trade_date)` constraint with `INSERT OR IGNORE` or `ON CONFLICT REPLACE` semantics
**Trigger:** Before unattended scheduled runs where re-runs are possible

---

### [L-08] portfolio_snapshots has no temporal uniqueness
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; no UNIQUE constraint on date
**Impact:** Multiple snapshots for the same day from retries or re-runs all persist. Queries that expect one row per day (e.g., equity curve) get duplicates.
**Fix:** Add a `snapshot_date TEXT` column with `UNIQUE` constraint, or add `UNIQUE(date(ts))` via a generated column
**Trigger:** Before building equity curve visualizations from portfolio_snapshots

---

### [L-09] pending_trades.suggested_shares is INT — trades.shares is REAL
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; schema.sql type comparison
**Impact:** If fractional shares are ever supported (Alpaca allows them), pending_trades cannot represent fractional quantities. Minor: currently all shares are whole numbers.
**Fix:** Change `suggested_shares INTEGER` to `suggested_shares REAL` in schema.sql
**Trigger:** Before enabling fractional share trading

---

### [L-10] No indexes on frequently filtered columns — full table scans at scale
**Status:** Open
**Discovered:** 2026-03-21 — DB audit; no indexes beyond `idx_cache_key` on `llm_response_cache`
**Impact:** `get_today_signals()` filters by `trade_date`, `get_ticker_detail()` by `(ticker, trade_date)`, `get_agent_performance()` by `(agent, prompt_version)`, `get_trade_history()` by `(ticker, status)` — all full table scans. Acceptable at 294 rows; degrades at 10K+.
**Fix:** Add composite indexes: `agent_signals(ticker, trade_date, agent)`, `trader_decisions(ticker, trade_date)`, `agent_calls(agent, prompt_version)`, `trades(ticker, status)`
**Trigger:** When any table exceeds 5,000 rows; or before deploying dashboard to serve real-time queries

---

### [L-11] No per-position daily mark-to-market trail
**Status:** Open
**Discovered:** 2026-03-21 — Q3 backtest analysis; a trade that went +5% then reversed to -2% is indistinguishable from one that slowly bled -2%
**Impact:** `trades` table records only entry_price and exit_price. `portfolio_snapshots` has aggregate unrealized_pnl but not per-position. Cannot reconstruct intra-hold price trajectory for individual trades without re-querying OHLCV data.
**Fix:** Either (a) add a `position_daily_marks` table logging (trade_id, date, mark_price, unrealized_pnl) daily, or (b) document that trajectory reconstruction is available via OHLCV + entry_date/exit_date and provide a utility function
**Trigger:** When analysing stop-loss effectiveness or hold-period behavior at scale

---

### [L-12] No filtered article count in agent_signals table
**Status:** Open
**Discovered:** 2026-03-21 — Q3 backtest analysis; cannot easily query how many articles the news analyst received after filtering
**Impact:** Article content IS stored in `agent_calls.raw_prompt` but requires parsing the prompt text to extract count. Filter before/after counts are logged to stdout only (`pipeline.py` lines 563-571), not persisted to DB. Debugging whether a news signal was based on 1 vs 5 articles requires log file access.
**Fix:** Add `article_count` integer field to `agent_signals` for the news agent, populated in `news_analyst.py` before returning the AnalystOutput
**Trigger:** When debugging news signal quality or comparing article volume to signal accuracy

---

### [L-13] Market regime not recorded at trade exit
**Status:** Open
**Discovered:** 2026-03-21 — Q3 backtest analysis; a trade entered in BULL that exits after a shift to BEAR is evaluated against unexpected conditions
**Impact:** `trades` table has no `exit_regime` column. `trader_decisions.market_regime` records regime at entry only. Regime at exit can be reconstructed from SPY/VIX OHLCV + exit_date, but not conveniently queryable.
**Fix:** Add `exit_regime TEXT` column to `trades` table; compute and store regime in `_close_position()` (backtester) and `close_trade()` (live)
**Trigger:** When analysing regime-shift impact on trade outcomes

---

### [L-14] No aggregated daily decision summary in backtest mode
**Status:** Open
**Discovered:** 2026-03-21 — Q3 backtest analysis; per-ticker decisions are logged individually but no consolidated day-level summary
**Impact:** In live mode, `run_daily_pipeline()` calls `_build_summary()` producing "BUY=1, SELL=0, HOLD=4". In backtest mode, `process_single_ticker()` is called directly — no day-level aggregation. Debugging requires scanning individual log lines.
**Fix:** Add a per-day summary `log.info()` at the end of the daily ticker loop in `run_backtest()`, e.g. "Day 2025-08-01: AAPL=HOLD(gated), MSFT=BUY(delta=3), NVDA=HOLD(delta=1)"
**Trigger:** Next backtest debugging session; low priority

---

═══════════════════════════════════════════════════════════════════════════════
SECTION 5 — DEFERRED DECISIONS
═══════════════════════════════════════════════════════════════════════════════

### [D-01] AI-driven exit signals — consciously deferred
**Status:** Deferred
**Discovered:** 2026-03-16 — proposed and analyzed in session; verdict: do not implement yet
**Rationale:** Current backtest has only 4 trades (2 hold_days, 2 backtest_end, 0 stop_loss). No empirical evidence that mechanical exits are suboptimal. SELL rate ~5% — running 6-agent pipeline on held positions costs 6× for a 5% actionable rate. P&L anchoring in prompt creates disposition-effect bias.
**Trigger:** After 30+ trades accumulated; if ≥20% of stop_loss exits were preceded by a bearish technical signal 1–2 days earlier, implement technical-only exit check (1 agent call, not 6). [M-06] must exist first.

---

### [D-02] Prompt A/B testing framework — deferred
**Status:** Deferred
**Discovered:** Described in PROJECT_SPEC; not yet built
**Rationale:** No baseline signal quality measurement exists yet. A/B framework only adds value once [M-07] calibration is in place.
**Trigger:** After [M-07] signal calibration is built and baseline accuracy is measured

---

### [D-03] SEC EDGAR historical fundamentals — deferred
**Status:** Deferred
**Discovered:** PROJECT_SPEC Section 24; [H-02]
**Rationale:** Requires significant scraping/parsing work. Worth doing only after a parallel backtest confirms fundamentals agent adds signal beyond technical + news.
**Trigger:** After parallel backtest comparison; estimated Step 27 in build order

---

### [D-04] PostgreSQL migration — deferred
**Status:** Deferred
**Discovered:** PROJECT_SPEC Section 24; [M-04]
**Rationale:** Single-user local deployment; WAL mode is sufficient. Migration cost is high; value only at multi-process or cloud scale.
**Trigger:** When deploying to cloud or running scheduler + dashboard as separate processes under sustained load

---

### [D-05] Require news confirmation for BUY trades
**Status:** Deferred
**Discovered:** 2026-03-21 — Q3 backtest analysis; News=BUY trades win at 77% vs News=HOLD trades at 55%
**Rationale:** Backtest evidence suggests news_signal=1 is a strong quality filter. However, requiring it would reduce trade count from 24 to 13 in the analysed quarter. With only one quarter of data, this could be overfitting. The news analyst signal feeds into researcher theses which feed into the trader — adding a hard gate bypasses the LLM deliberation layer.
**Trigger:** After validating on a second quarter (Oct-Dec 2025). If News=BUY dominance holds across two periods, implement as a Python-level gate in `orchestrator.py` between analyst and researcher stages.

---

### [D-06] Raise min_conviction_delta from 2 to 3
**Status:** Deferred
**Discovered:** 2026-03-21 — Q3 backtest analysis; delta=2 trades 61% WR / avg +$3.35; delta=3 trades 100% WR / avg +$7.02
**Rationale:** Only 4 delta=3 samples — not statistically significant. Raising the gate would have blocked 16 of 24 trades in the analysed quarter. The current delta=2 gate already filters effectively; tightening prematurely risks over-fitting to a small sample.
**Trigger:** After 50+ trades accumulated across multiple quarters. If delta>=3 continues to outperform delta=2 with statistical significance (p<0.05 on win rate difference), raise `risk.min_conviction_delta` from 2 to 3 in config.yaml.

---

═══════════════════════════════════════════════════════════════════════════════
ITEM COUNT SUMMARY
═══════════════════════════════════════════════════════════════════════════════

| Section         | Count |
|-----------------|-------|
| CRITICAL        | 6     |
| HIGH            | 8     |
| MEDIUM          | 16    |
| LOW             | 14    |
| DEFERRED        | 6     |
| **Total**       | **50** |
