## 2026-03-28 21:28:15

- **`.github/workflows/tests.yml`** — `pip install pytest` in CI (not in `requirements.txt`); run `python -m pytest` so the runner always finds the module.
- **`context/tests/test-framework.md`** — Document CI pytest install.
- Tests: local `python -m pytest tests/ -q --tb=line` — 300 passed (pre-push).

## 2026-03-28 21:27:13

- **`scheduler/scheduler.py`** — `_check_data_freshness` uses `DATA_DIR` + `/ohlcv` (matches `pipeline` and Railway `start.sh`), not only `{project}/data/ohlcv`.
- **`tests/test_scheduler_thread.py`** — Freshness tests for `DATA_DIR` and stale mtimes.
- **`context/dashboard_execution.md`** — Document health data path.
- Tests: `python -m pytest tests/ -q --tb=line` — 300 passed, 0 failed.

## 2026-03-28 21:22:17

- **`tests/test_execution.py`** — `autouse` fixture mocks `execution.executor.send_alert` (queued / executed / failed trade alerts were hitting real Telegram with `.env` keys).
- **`dashboard/main.py`** — `POST /api/telegram/test` returns skipped response when `PYTEST_CURRENT_TEST` is set (no “working correctly” spam during pytest-driven requests).
- **`context/tests/test-framework.md`** — Document executor Telegram mock convention.
- Tests: `python -m pytest tests/ -v --tb=short` — 298 passed, 0 failed.

## 2026-03-28 21:19:09

- **`execution/alpaca_broker.py`** — After `submit_order`, if `filled_avg_price` is missing, poll `get_order_by_id` until `FILLED` / `DONE_FOR_DAY` with fill, terminal reject, or `execution.order_fill_poll_*` timeout; `OrderResult` carries real fill price/qty when successful.
- **`config/config.yaml`** — `order_fill_poll_timeout_sec`, `order_fill_poll_interval_sec` under `execution`.
- **`tests/test_execution.py`** — Alpaca poll tests; stub `OrderStatus`/`OrderSide`/`TimeInForce` enums; `_ensure_alpaca_mocks` before app imports; repair broken enum modules.
- **`context/config_system.md`**, **`context/dashboard_execution.md`** — Document fill polling.
- Tests: `python -m pytest tests/ -v --tb=short` — 298 passed, 0 failed.

## 2026-03-28 21:09:56

- **`execution/executor.py`** — Do not call `open_trade` when `place_market_order` returns no `filled_price`; return failed `OrderResult` + WARNING alert (`execute_approved_trade`, `execute_auto_trade`).
- **`pipeline/orchestrator.py`** — `_apply_filled_auto_trade_to_portfolio`; `run_daily_pipeline` reloads `get_open_positions()` every ticker and syncs `portfolio.open_positions`; updates cash/invested after confirmed auto fills.
- **`tests/test_execution.py`** — Pending accept / no fill price → no `open_trade`.
- **`tests/test_orchestrator.py`** — `test_run_daily_pipeline_refreshes_open_positions_each_ticker`.
- **`context/dashboard_execution.md`**, **`TECHNICAL_DEBT.md`** — [M-19] note on in-memory vs broker portfolio.
- Tests: `python -m pytest tests/ -v --tb=short` — 294 passed, 0 failed.

## 2026-03-28 20:04:27

- **`scripts/smoke_test_alpaca.py`** — Local Alpaca paper smoke: load `.env`, `get_broker()`, account/clock/quote/positions; optional market buy/sell. Waits for filled long before sell (avoids Alpaca wash-trade rejection when buy is still pending). Shorter wait when market closed.
- Tests: `python -m pytest tests/ -v --tb=short` — 291 passed, 0 failed.

## 2026-03-28 19:39:16

- **`pipeline/orchestrator.py`** — When `dashboard.auto_trade` is true, call `execute_auto_trade()` (real Alpaca order + DB + Telegram) instead of only `open_trade()` with empty `alpaca_order_id`.
- **`config/config.yaml`** — `dashboard.auto_trade: true` (system approves; no manual dashboard step for paper pipeline).
- **`.env.example`** — Alpaca keys + note that Finnhub is news-only.
- **`context/`** — `dashboard_execution.md`, `config_system.md`: Finnhub vs Alpaca roles.
- **`tests/test_orchestrator.py`** — Mock `execute_auto_trade` with `OrderResult`.
- Tests: `python -m pytest tests/ -v --tb=short` — 291 passed.

## 2026-03-28 18:47:47

- **`tests/test_dashboard_index_js_syntax.py`** — Extracts non-`src` inline `<script>` bodies from `dashboard/static/index.html` and validates with `node --check`; fails in CI if `GITHUB_ACTIONS` and Node missing.
- **`.github/workflows/tests.yml`** — Ubuntu + Python 3.13 + Node 20 + TA-Lib compile + `pytest tests/`.
- **`context/tests/test-framework.md`** — Document dashboard JS syntax test.
- Tests: `python -m pytest tests/ -q --tb=line` — 291 passed.

## 2026-03-28 18:44:02

- **`dashboard/static/index.html`** — Removed stray `}` after `renderBacktestError` (line ~1124) that caused `Uncaught SyntaxError: Unexpected token '}'` and left the UI stuck on "Loading…".
- Tests: `python -m pytest tests/test_dashboard.py -q --tb=line` — 28 passed.

## 2026-03-28 18:35:55

- **`.gitignore`** — `reports/production_*.json`; pytest/ruff/mypy/hypothesis/coverage artifacts; OS/editor noise (`.DS_Store`, `Thumbs.db`, swap files).
- **Git** — commit scripts (`pull_railway_backtesting`, `summarize_backtest_snapshot`), `tests/test_summarize_backtest_snapshot.py`, `changes_log.md`; push to `origin/main`.
- Tests: `python -m pytest tests/ -q --tb=line` — 289 passed.

## 2026-03-28 18:11:09

- **`scripts/summarize_backtest_snapshot.py`** — Builds compact `DIGEST.md` + `digest.json` from `./backtesting/trading.db` and `logs/*.json` (streaming JSONL; no raw prompts in output). ~1–5 KB typical.
- **`tests/test_summarize_backtest_snapshot.py`** — Subprocess smoke test on tiny fixture.
- **`scripts/pull_railway_backtesting.py`** — README line pointing to summarizer after pull.
- Tests: `python -m pytest tests/ -v --tb=short` — 289 passed, 0 failed.

## 2026-03-28 18:03:07

- **`scripts/pull_railway_backtesting.py`** — Pull `/data/db/trading.db` and `/data/logs/*.json` from linked Railway service into `./backtesting/` using `railway ssh` + `base64 -w0` (avoids binary corruption from raw `cat` on Windows). Writes `backtest_runs.json` when the table exists, else error + `tables` list. Resolves `railway.cmd` for subprocess on Windows.
- **`.gitignore`** — Ignore `/backtesting/` (large production snapshots).
- Tests: `python -m pytest tests/ -v --tb=short` — 288 passed, 0 failed.

## 2026-03-22 02:07:25

- **Context file optimization** — reduced instructional files from ~2,528 to ~1,488 lines (~41% reduction).
- **Deduplication:** Data contracts, risk rules, market regime, agent patterns — each now has one canonical source with cross-references elsewhere. Eliminated 3x copies of dataclass definitions, 4x copies of risk rules/market regime.
- **Merge:** `context/known_limitations.md` (134 lines) absorbed into `TECHNICAL_DEBT.md` (all items already existed). "Mandatory Caveat for Backtest Reporting" moved to `context/evaluation.md`.
- **Verbosity:** `config_system.md` YAML schema dump replaced with pointer to config.yaml (-110 lines). `logging_db.md` SQL schemas replaced with compact summary table (-120 lines). `agents.md` indicator table compressed (-16 lines). `data_pipeline.md` eval section replaced with cross-ref (-14 lines).
- **Files modified:** CLAUDE.md, .claude/rules/{agent-contracts,architecture,risk-rules,context-sync}.md, .cursor/rules/{agent-contracts,architecture,risk-rules,context-sync}.mdc, context/{agents,config_system,logging_db,data_pipeline,llm_providers,llm_cache,risk_manager,evaluation}.md
- **Files deleted:** context/known_limitations.md
- All 234 tests pass. `pytest tests/ -v --tb=short` — 234 passed, 0 failed.

## 2026-03-22 01:05:13

- **Context file audit & sync** — audited all 10 context/*.md files against actual codebase.
- 7 files updated: `config_system.md` (16 sections, added risk/data/pipeline/telegram keys), `agents.md` (added agent_call_id to dataclasses, fixed VIX threshold, added conviction delta/neutral gate/fundamentals price context docs), `risk_manager.md` (added ATR stop-loss section, long_only param, updated evaluate_trade signature), `logging_db.md` (portfolio_snapshots 4 new columns, agent_calls parse_failed column, function count 21→28, parse failure functions), `dashboard_execution.md` (telegram test route, scheduler telegram alerts), `known_limitations.md` (Finnhub replaces Alpaca, news filters, commission model, earnings lookahead), `data_pipeline.md` (minor prior changes).
- 3 files already current: `evaluation.md`, `llm_providers.md`, `llm_cache.md`.
- Also updated PROJECT_SPEC.md Section 26: Steps 18-19 marked ✅ Done (234 tests).
- Tests: 234 passed, 0 failed (documentation only, no code changes).

## 2026-03-21 22:57:57

- **TECHNICAL_DEBT.md** — Logged 9 new items from Q3 backtest analysis (28 trades, 46.4% WR, +$2.99 net P&L).
- Each claim was verified against actual code before logging. Items A+F merged (same root cause).
- New MEDIUM items: M-16 (no per-ticker trade cooldown), M-17 (commission model overstates costs at 0.5%/side), M-18 (neutral-gate HOLDs invisible in DB).
- New LOW items: L-11 (no per-position mark-to-market), L-12 (no article count in agent_signals), L-13 (no exit regime in trades), L-14 (no daily decision summary in backtest).
- New DEFERRED items: D-05 (require news confirmation for BUY — needs second quarter validation), D-06 (raise conviction delta to 3 — needs 50+ trade sample).
- Item count: 41 → 50 (6C, 8H, 16M, 14L, 6D).
- Tests: 234 passed, 0 failed (no code changed, documentation only).

## 2026-03-21 20:14:10

- **News article quality filters** — addresses audit finding that ~70-80% of Finnhub articles are irrelevant to tagged ticker.
- `pipeline/pipeline.py`: Added `import re`, `TICKER_NAMES` dict (20 tickers + SPY), four filter functions (`_filter_empty_summaries`, `_filter_articles_by_relevance`, `_deduplicate_articles`, `_apply_news_filters`). Filters inserted at both return paths in `fetch_news_for_day()` — after cache read and after API fetch. Raw data stays in cache; filters re-applied on every read.
- `config/config.yaml`: Added `data.news_filters` section (relevance_enabled, empty_summary_min_words, dedup_enabled, dedup_threshold). Updated prompt pointer `news_analyst: news_analyst_v2`.
- `prompts/news_analyst_v2.txt`: New prompt version adding article age weighting, source quality tiers, and thin coverage confidence cap rules.
- `tests/test_finnhub.py`, `tests/test_tiingo.py`: Updated mock configs in dispatch/fallback/cache tests to include `news_filters` with filters disabled. Extended cache test summary to pass min_words threshold.
- `tests/test_news_filters.py`: New test file with 20 unit tests covering relevance (incl. short tickers V/MA), empty summary, deduplication, combined pipeline, config flags, and edge cases.
- `context/data_pipeline.md`: Documented filter pipeline, order, config keys, and JPM known limitation.
- `TECHNICAL_DEBT.md`: Updated H-05 with news quality filter note and JPM false positive limitation.
- Smoke test results: AAPL 10→2, MSFT 10→3, NVDA 10→3, JPM 10→5, XOM 10→2.
- `pytest tests/ -v --tb=short` → 234 passed, 0 failed.

## 2026-03-16 21:38:47

- `config/config.yaml`: Added `long_only: true` under `risk:` section.
- `risk/risk_manager.py`: Added `long_only: bool | None = None` kwarg to `evaluate_trade()`; if `long_only=True` and `decision_str == "SELL"`, returns `RiskDecision(approved=False, rejection_reason="long_only: no short selling")`; reads from `cfg["risk"].get("long_only", False)` when kwarg is None.
- `pipeline/orchestrator.py`: Added `long_only: bool | None = None` kwarg to `process_single_ticker()`; passed through to `evaluate_trade()`.
- `backtest/backtester.py`: Added `long_only: bool | None = None` to `run_backtest()`; threads it to `pipeline_fn`; added `--long-only/--no-long-only` CLI arg; added pre/post cache entry count to output — shows `before=X, after=Y, new_writes=Z` plus "(all hits, 0 new writes)" on second run.
- `tests/test_backtester.py`: Updated `_pipeline` mock to accept `**kwargs` (for `long_only` passthrough); added `long_only: False` to `_test_config()` `risk` block to avoid blocking test SELL signals.
- FIX 1 verified: run 1 wrote 4 new cache entries; run 2 had 0 new writes (100% cache hits, near-instant).
- FIX 2 verified: long_only logic in risk_manager blocks SELL when `risk.long_only=true` in config.
- Test suite: `pytest tests/ -v --tb=short` → 159 passed, 0 failed.

## 2026-03-15 21:07:02

- `db/schema.sql`: Added 4 columns to `portfolio_snapshots` — `starting_capital`, `realized_pnl`, `unrealized_pnl`, `commission_paid`.
- `db/db.py`: Added migration ALTERs for the 4 new columns in `init_db()`; updated `insert_portfolio_snapshot()` to accept and write them; fixed connection leak in `open_trade()` (conn.close() in except path).
- `backtest/backtester.py`: Added `trade_id: int = 0` to `BacktestPosition`; added `db_path` kwarg to `_open_position`, `_close_position`, `_check_exits`; in `run_backtest` — auto-resolves db_path from config (None in tests), calls `db_init_db`, threads db_path, writes daily `portfolio_snapshots`, tracks `realized_pnl_running`; added `--capital` CLI arg (default 2000); replaced print block with detailed `=== PORTFOLIO SUMMARY ===`, `=== TRADE LOG ===`, `=== POSITION SIZING USED ===`.
- `execution/executor.py`: Added `get_paper_balance()` stub (calls `broker.get_account_value()`, logs warning on None/exception, returns None as fallback signal to caller).
- `tests/test_backtester.py`: Added `test_trades_and_snapshots_written_to_db` — uses `tmp_path`, real `init_db`, mocked pipeline; asserts ≥1 CLOSED trade in SQLite and ≥1 snapshot with `starting_capital` column populated.
- Integration test: `python backtest/backtester.py --split validate --start 2022-01-28 --end 2022-01-28 --tickers AAPL,MSFT,NVDA,JPM,XOM --capital 2000` → 1 trade (MSFT SELL), trades table has row, portfolio_snapshots has row with all 4 new columns, P&L summary printed.
- Test suite: `python -m pytest tests/ -v --tb=short` → 159 passed, 0 failed.

## 2026-03-15 20:04:33

- Ran both evaluation harnesses on validate split: `baseline_eval.py` and `trader_eval.py`.
- Fixed UnicodeEncodeError in `evaluation/baseline_eval.py` line 377 — replaced Unicode arrows with ASCII `->`.
- Created `reports/eval_summary.md` with side-by-side metrics (baseline / LLM / trader / random), per-ticker table, decision distribution, narrative, and data-gap root-cause analysis.
- Saved `logs/baseline_eval_validate.json` and `logs/trader_eval_validate.json` as machine-readable outputs.
- Key finding: only 13 usable samples (AAPL, 1 day) due to missing OHLCV cache for 19/20 tickers. Results not statistically significant; primary next action is to populate OHLCV for the full universe.
- Test suite: `python -m pytest tests/ -v --tb=short` → 158 passed, 0 failed.

## 2026-03-15 18:00:00 (approximate)

- Implemented `evaluation/baseline_eval.py` and `evaluation/__init__.py` to evaluate the technical baseline vs LLM signals against 5-business-day forward returns, including confusion-matrix metrics and a random-decision baseline on the same samples.
- Added `tests/test_baseline_eval.py` to validate forward-return calculation, label mapping, and metric aggregation logic, and confirmed the full pytest suite passes via `python -m pytest tests/ -v --tb=short`.
- Updated `context/data_pipeline.md` to document the evaluation harness’s use of OHLCV cache, forward-return computation, ground-truth labels, and deterministic recomputation of the baseline signal.

## 2026-03-15 18:20:00 (approximate)

- Enhanced `evaluation/baseline_eval.py` with a configurable horizon (`--horizon`), naive per-sample return metrics for baseline/LLM/random (BUY→+r, SELL→-r, HOLD→0), per-ticker accuracy summaries (top/bottom 5 tickers with sufficient samples), and an optional `--json-out` argument to write a full metrics report to disk.
- Extended `tests/test_baseline_eval.py` to cover the new `_compute_strategy_returns` helper and adjusted numerical tolerances for floating-point comparisons, then re-ran `python -m pytest tests/ -v --tb=short` and verified all 157 tests pass.

## 2026-03-15 18:45:33

- Implemented `evaluation/trader_eval.py` to evaluate final `TraderDecision.decision` BUY/SELL/HOLD outputs against 5-business-day forward returns using the existing OHLCV cache and lookahead-safe `_compute_forward_return`, including confusion-matrix metrics, naive per-sample return metrics (BUY→+r, SELL→-r, HOLD→0) for trader and random baselines, and per-ticker trader accuracy summaries.
- Added `tests/test_trader_eval.py` to validate trader confusion/accuracy aggregation behavior on a small synthetic example, and re-ran `python -m pytest tests/ -v --tb=short`, confirming all 158 tests now pass.

## 2026-03-15 18:49:54

- Created `context/evaluation.md` to document the shared evaluation patterns (forward-return definition, ground-truth labels, naive return metrics, random baselines) and the behavior of `evaluation/baseline_eval.py` and `evaluation/trader_eval.py`, ensuring future agents load a single, up-to-date context module when working on evaluation code.

## 2026-03-15 18:53:26

- Updated `.cursor/rules/context-sync.mdc` to include the new `context/evaluation.md` module in the context inventory and to add an explicit trigger rule for evaluation harness changes, so future sessions must keep the evaluation context file synchronized with any updates to the baseline or trader evaluation logic.


## 2026-03-16 22:54:15

- **H-04 resolved:** Fetched and cached `data/ohlcv/SPY.parquet` and `data/ohlcv/^VIX.parquet` (1760 rows each, 2017-01-03 to 2023-12-29) via `pipeline.fetch_ohlcv`. `compute_market_regime()` now returns real BULL/BEAR/NEUTRAL instead of always NEUTRAL. Spot-checked: 2022-01-03=BULL, 2022-06-15=BEAR, 2022-10-14=BEAR, 2023-03-01=NEUTRAL.
- **H-06 updated:** Added `Immediate workaround` and `Note` to TECHNICAL_DEBT.md H-06 entry: use `--capital 6000` for next run; flagged that current Jan–Mar 2022 backtest results reflect direction quality only, not position sizing.
- `TECHNICAL_DEBT.md`: H-04 status → Resolved; H-06 note added.

## 2026-03-16 23:19:43

- **utils/telegram_bot.py** (new): `send_alert(message, level) -> bool` — async python-telegram-bot v20+ wrapped in `ThreadPoolExecutor + asyncio.run()` for sync/async compatibility; 10s network timeout; 5-min in-memory rate-limit per message key; fails silently on missing env vars or network errors.
- **tests/test_telegram_bot.py** (new): 6 unit tests — missing token, missing chat_id, emoji prefix (CRITICAL → 🚨), network failure, all 7 levels have emoji, rate-limit suppresses duplicate; all mock `telegram.Bot`, no real network calls.
- **config/config.yaml**: Added `telegram:` section with `enabled: true` and 7 alert flags.
- **.env.example**: Added `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` entries.
- **requirements.txt**: Added `python-telegram-bot>=20.0`.
- **scheduler/scheduler.py**: Imported `send_alert`; added 3 morning-run abort alerts (Claude down, Alpaca down, kill switch), 1 run-complete summary alert, 2 stop-loss alerts (success/failure); added `daily_summary()` function (queried at 16:15 ET); registered in `start_scheduler()`.
- **execution/executor.py**: Imported `send_alert`; added trade-queued alert in `submit_for_approval()`, trade-executed and trade-failed alerts in `execute_approved_trade()`, auto-trade-executed alert in `execute_auto_trade()`.
- **dashboard/main.py**: Added `POST /api/telegram/test` endpoint.
- **dashboard/static/index.html**: Added "Test Telegram" button + `testTelegram()` JS function in System Health view.
- **TECHNICAL_DEBT.md**: C-03 status → In Progress; updated Fix field with implementation details.
- Test suite: `pytest tests/ -v --tb=short` → **165 passed, 0 failed** (6 new telegram tests added).

## 2026-03-19 03:22:48

**4 backtest fixes implemented in sequence, 182 tests passing.**

- **FIX 1 — trader_decision_id propagation (M-12 → Resolved):**
  - `pipeline/orchestrator.py`: Added `result["trader_decision_id"] = trader_decision_id` after `_log_trader_decision()`.
  - `backtest/backtester.py`: Added `trader_decision_id` kwarg to `_open_position()`, extracted from pipeline result, passed to `db.open_trade()`.
  - `tests/test_backtester.py`: Added `test_trader_decision_id_propagated` (inserts real trader_decision row, verifies FK in trades table).

- **FIX 2 — Conviction delta gate:**
  - `agents/trader.py`: After existing conviction overrides, added delta gate: `abs(bull_conv - bear_conv) < min_conviction_delta` → force HOLD. Reads `risk.min_conviction_delta` from config (default 2).
  - `config/config.yaml`: Added `min_conviction_delta: 2` under `risk:`.
  - `tests/test_trader.py`: Added 4 tests — tied conviction (delta=0 → HOLD), delta=1 → HOLD, delta=2 → BUY allowed, configurable min_delta=3.

- **FIX 3 — Fundamentals analyst enrichment + file cache:**
  - `agents/fundamentals_analyst.py`: Added per-ticker JSON file cache at `data/fundamentals/{ticker}.json`; added `_compute_price_context()` (5d/20d change %, 52w high/low distance, ATR14/price %); added `ohlcv_df` param to `analyze()`; extended `_build_user_prompt()` with PRICE CONTEXT section.
  - `pipeline/orchestrator.py`: Passed `ohlcv_df=ohlcv_df` to fundamentals analyst.
  - `tests/test_analysts.py`: Added 5 tests — price context varies by date, no lookahead, insufficient data handling, cache write/read, prompt includes price context. Updated 2 existing tests with `monkeypatch.chdir(tmp_path)` for cache isolation.

- **FIX 4 — Neutral signal gate:**
  - `pipeline/orchestrator.py`: After 3 analysts, if all signals=0 and `pipeline.neutral_signal_gate: true`, returns early with HOLD (skips researchers + trader).
  - `config/config.yaml`: Added `pipeline: neutral_signal_gate: true`.
  - `tests/test_orchestrator.py`: Added 3 tests — gate skips researchers/trader, passes when any signal nonzero, disabled by config.

- **Context updates:** `context/agents.md` (conviction delta gate, neutral gate, price context), `context/risk_manager.md` (min_conviction_delta param).
- **TECHNICAL_DEBT.md:** M-12 → Resolved; added M-13 (earnings proximity lookahead).
- Test suite: `pytest tests/ -v --tb=short` → **182 passed, 0 failed** (23 new tests added).

## 2026-03-21 12:40:04

**Swapped news provider from Tiingo → Finnhub (free tier).**

- **pipeline/pipeline.py**: Added `_fetch_finnhub_news()` (~95 lines) with Finnhub Company News API integration. Client-side time filtering on UNIX timestamps for lookahead safety (Finnhub `from`/`to` are date-only). Field mapping: `source→author`, `datetime(UNIX)→created_at(ET ISO)`, `related(csv string)→symbols(list)`. Rate limiting: 1.0s default via `FINNHUB_RATE_LIMIT_SLEEP` env var. 429 retry: 2 attempts, 60s wait. Updated provider dispatch from ternary to if/elif/else supporting `finnhub`/`tiingo`/`yfinance`.
- **config/config.yaml**: Changed `news_provider: "tiingo"` → `news_provider: "finnhub"`.
- **tests/test_finnhub.py** (new): 13 tests — schema validation, `source→author` mapping, `related→symbols` list conversion, UNIX→ET timezone conversion, lookahead filtering (10:00 ET article excluded), missing API key, network error, 429 retry, empty response, word truncation, dispatch selection, fallback window dispatch.
- **context/data_pipeline.md**: Added Finnhub provider documentation (endpoint, auth, rate limits, field mapping, client-side filtering).
- **TECHNICAL_DEBT.md**: H-05 status → In Progress; updated fix description with Finnhub integration details.
- Smoke test: `fetch_news_for_day("AAPL", "2026-03-19")` → 10 articles, correct schema (6 fields), no raw Finnhub fields leaked, cache write/read verified.
- OHLCV data check: all 20 tickers + SPY + ^VIX cover 2021-06 to 2022-03 only. 2025 backtest requires OHLCV data refresh.
- Test suite: `pytest tests/ -v --tb=short` → **210 passed, 0 failed** (13 new Finnhub tests added).
