Confirmed. This session has two parts. Complete Part 1 fully before 
starting Part 2.

═══════════════════════════════════════════════════════════════
PART 1 — ADD A NEW CURSOR RULE: tests-always.mdc
═══════════════════════════════════════════════════════════════

Create .cursor/rules/tests-always.mdc with the following content:

---
description: Run tests after every implementation session
globs: ["**/*.py"]
alwaysApply: true
---

# Test Integrity Rule

## MANDATORY — runs at the end of every session that creates or 
## modifies any .py file

After completing any implementation task, you MUST:

1. Run the full test suite:
   pytest tests/ -v --tb=short

2. If any test fails:
   - Fix the implementation first (not the test)
   - Only fix the test if the test itself is provably wrong
   - Never skip, xfail, or comment out a failing test to make 
     the suite pass
   - Re-run until all tests pass before closing the session

3. Report in your session-end summary:
   - The exact pytest output (last 20 lines minimum)
   - Final count: X passed, 0 failed, 0 errors
   - Any implementation bugs discovered and fixed by the tests

4. If the test suite does not exist yet for the current module,
   say so explicitly — do not silently skip this step.

This rule exists because a passing test suite is the only 
reliable signal that new code has not broken existing behaviour.
Never close a session with a failing test.

---

═══════════════════════════════════════════════════════════════
PART 2 — BUILD THE UNIT TEST SUITE (Steps 1–10)
═══════════════════════════════════════════════════════════════

FRAMEWORK AND LOCATION
- Use pytest only. No unittest, no nose, no other framework.
- All files go in tests/
- Never make real network calls in any test
- Mock at the boundary only: _call_llm, yf.Ticker, Alpaca clients
- Use pytest monkeypatch or unittest.mock.patch — no third-party 
  mocking libraries
- Every mock LLM response must be a valid JSON string matching 
  the exact output schema for that agent

─────────────────────────────────────────────
FILES TO CREATE
─────────────────────────────────────────────

tests/__init__.py
tests/conftest.py
tests/test_db.py
tests/test_config.py
tests/test_pipeline.py
tests/test_analysts.py
tests/test_researchers.py
tests/fixtures/__init__.py
tests/fixtures/sample_snapshot.json
tests/fixtures/sample_news.json

─────────────────────────────────────────────
tests/conftest.py — shared fixtures
─────────────────────────────────────────────

Provide the following pytest fixtures available to all test files:

tmp_db(tmp_path)
  Initialises a fresh SQLite db in a temp directory using 
  db/db.py init_db(). Returns the Path. Use in all db tests — 
  never touch db/trading.db.

sample_snapshot()
  Returns a dict matching the pipeline snapshot schema for ticker 
  AAPL and trade_date 2024-03-15. Load from 
  tests/fixtures/sample_snapshot.json. All dates in ohlcv_today, 
  ohlcv_5d, ohlcv_20d must be strictly before 2024-03-15.

sample_news()
  Returns a list of 3 article dicts with keys: headline, summary, 
  url, author, created_at, symbols. created_at values must be 
  before 09:30 ET on 2024-03-15. Load from 
  tests/fixtures/sample_news.json.

sample_ohlcv_df()
  Returns a pd.DataFrame with 60 rows of realistic OHLCV data. 
  Columns: open, high, low, close, volume. DatetimeIndex. Latest 
  row dated 2024-03-14 (one day before trade_date). Values must 
  be realistic enough for RSI and SMA50 to compute to real 
  numbers (not NaN).

─────────────────────────────────────────────
tests/test_db.py
─────────────────────────────────────────────

test_init_db_creates_all_tables
  Call init_db(tmp_db), query sqlite_master for type="table", 
  assert all 9 table names are present: agent_calls, 
  agent_signals, researcher_outputs, trader_decisions, trades, 
  positions, portfolio_snapshots, prompt_versions, system_health.

test_insert_agent_call_returns_integer_id
  Insert one agent_call row with realistic values. Assert the 
  returned id is an int >= 1.

test_insert_agent_signal_foreign_key_stored
  Insert an agent_call, use its id as agent_call_id when 
  inserting an agent_signal. Query the signal row back and assert 
  agent_call_id matches.

test_open_and_close_trade_pnl_calculation
  Open a trade: ticker=AAPL, direction=BUY, entry_price=100.0, 
  shares=10. Close at exit_price=104.0. Assert pnl_pct is 
  approximately 0.04 (within 0.001 tolerance) and pnl_usd is 
  approximately 40.0.

test_close_trade_removes_from_positions
  Open a trade, close it, call get_open_positions(), assert AAPL 
  is not present in the returned list.

test_get_trade_history_respects_limit
  Insert 5 trades, call get_trade_history(limit=3), assert 
  exactly 3 rows returned.

test_insert_portfolio_snapshot_stores_correctly
  Call insert_portfolio_snapshot(total_value=10000, cash=7000, 
  invested=3000, drawdown_pct=-0.02, open_positions=2). 
  Query the row back and assert all values match.

test_estimate_cost_haiku_greater_than_zero
  estimate_cost("claude-haiku-4-5-20251001", 1000, 500) 
  returns a float > 0.

test_estimate_cost_sonnet_greater_than_haiku
  For the same token counts, sonnet cost must be greater than 
  haiku cost.

test_no_exception_on_none_optional_fields
  Call insert_agent_call with None for every optional field 
  (raw_prompt, raw_response, parsed_output, cost_usd, 
  latency_ms). Must not raise. Must return an int.

─────────────────────────────────────────────
tests/test_config.py
─────────────────────────────────────────────

test_load_config_returns_dict_with_required_keys
  load_config() returns a dict containing all of these top-level 
  keys: universe, models, prompts, risk, conviction_sizing, data, 
  backtest, performance_targets, scheduler, dashboard, alerts, 
  logging.

test_analyst_model_is_haiku
  cfg["models"]["analyst"] == "claude-haiku-4-5-20251001"

test_researcher_and_trader_model_is_sonnet
  cfg["models"]["researcher"] == "claude-sonnet-4-6" and 
  cfg["models"]["trader"] == "claude-sonnet-4-6"

test_all_prompt_keys_have_files_on_disk
  For every value in cfg["prompts"], assert that 
  prompts/{value}.txt exists on disk. This test will fail 
  immediately if a prompt file is missing or misnamed.

test_risk_values_within_safe_bounds
  stop_loss_pct is between 0.01 and 0.10.
  kill_switch_drawdown is between 0.05 and 0.30.
  max_position_pct is between 0.01 and 0.10.
  max_portfolio_exposure is between 0.10 and 0.50.

test_load_prompt_returns_nonempty_tuple
  load_prompt("news_analyst") returns (str, str), both non-empty.

test_load_prompt_unknown_key_raises
  load_prompt("nonexistent_agent") raises an exception — 
  must never return None silently.

test_backtest_split_non_overlapping
  train_end < validate_start and validate_end < test_start. 
  Parse all four values as date strings and compare.

test_universe_has_20_tickers
  len(cfg["universe"]["tickers"]) == 20

─────────────────────────────────────────────
tests/test_pipeline.py
─────────────────────────────────────────────

THESE ARE THE MOST CRITICAL TESTS IN THE PROJECT.
If any lookahead test fails, every backtest result is invalid.
Do not mock these — use the real sample_snapshot fixture.

test_no_lookahead_in_ohlcv_today
  sample_snapshot()["ohlcv_today"]["date"] must be strictly 
  less than "2024-03-15" as a string comparison.

test_no_lookahead_in_5d_window
  Every row in sample_snapshot()["ohlcv_5d"] must have 
  row["date"] < "2024-03-15".

test_no_lookahead_in_20d_window
  Every row in sample_snapshot()["ohlcv_20d"] must have 
  row["date"] < "2024-03-15".

test_news_articles_before_market_open
  Every article in sample_news() must have created_at before 
  09:30:00 ET on 2024-03-15. Parse created_at as datetime, 
  localise to ET, and assert.

test_snapshot_has_all_required_keys
  sample_snapshot() contains: ticker, trade_date, ohlcv_today, 
  ohlcv_5d, ohlcv_20d, news.

test_ohlcv_today_has_all_price_fields
  ohlcv_today contains: date, open, high, low, close, volume. 
  None of the numeric fields are None or NaN.

test_ohlcv_5d_has_five_rows
  len(sample_snapshot()["ohlcv_5d"]) == 5

test_news_fetch_without_alpaca_keys_returns_empty_list
  Temporarily clear ALPACA_API_KEY and ALPACA_SECRET_KEY from 
  the environment. Call fetch_news_for_day for any ticker. 
  Assert it returns an empty list without raising.

─────────────────────────────────────────────
tests/test_analysts.py
─────────────────────────────────────────────

All LLM calls must be mocked. Never call the Claude API in tests.
Mock _call_llm to return a pre-written valid JSON string.
Use the exact JSON schema defined in context/agents.md for 
each agent's output.

TECHNICAL ANALYST:

test_compute_indicators_returns_no_pandas_objects
  THE CRITICAL BOUNDARY TEST.
  Call _compute_indicators(sample_ohlcv_df()). For every value 
  in the returned dict, assert:
    assert not isinstance(val, (pd.Series, pd.DataFrame))
  If this fails, raw pandas objects are crossing into the LLM.

test_compute_indicators_has_all_required_keys
  Returned dict contains exactly these keys: close, prev_close, 
  price_change_pct, sma50, sma200, golden_cross, rsi, high_5d, 
  low_5d, volume_avg_5d, data_points.

test_compute_indicators_60_rows_produces_real_sma50_and_rsi
  With 60 rows, sma50 must be a float (not "N/A") and rsi must 
  be a float between 0 and 100 (not "N/A"). sma200 may be "N/A".

test_compute_indicators_10_rows_degrades_gracefully
  Pass a 10-row DataFrame. sma50 must be "N/A" and golden_cross 
  must be "N/A". Must not raise.

test_build_user_prompt_contains_ticker_and_regime
  _build_user_prompt("AAPL", "2024-03-15", indicators_dict, 
  "BULL") output must contain "AAPL" and "BULL".

test_build_user_prompt_contains_no_dataframe_repr
  The returned string must not contain "DataFrame" or "Series".

test_analyst_output_signal_is_valid
  Mock _call_llm to return valid JSON with signal=1. The 
  returned AnalystOutput.signal must be exactly 1 (int).

test_analyst_output_confidence_clamped
  Mock _call_llm to return confidence=1.8. The returned 
  AnalystOutput.confidence must be 1.0.

NEWS ANALYST:

test_prepare_articles_truncates_over_500_words
  Create an article with a 600-word summary. After 
  _prepare_articles(), the result must be <= 150 words.

test_prepare_articles_preserves_short_articles
  A 50-word article must not be modified by _prepare_articles().

test_build_user_prompt_numbers_articles_correctly
  With 3 articles, the prompt must contain the substrings 
  "Article 1", "Article 2", "Article 3".

test_empty_news_list_returns_neutral_signal
  Mock fetch_news returning []. The agent must return 
  AnalystOutput with signal=0 and confidence <= 0.3 
  without raising.

FUNDAMENTALS ANALYST:

test_fetch_fundamentals_empty_info_returns_none_values
  Mock yf.Ticker(ticker).info to return {}. 
  _fetch_fundamentals() must return a dict where all ratio 
  values are None. Must not raise.

test_fetch_fundamentals_yfinance_exception_returns_none_values
  Mock yf.Ticker to raise Exception("network error"). 
  _fetch_fundamentals() must return a dict of None values. 
  Must not raise.

test_build_user_prompt_none_values_formatted_as_na
  Call _build_user_prompt() with a fundamentals dict where all 
  ratio values are None. The output string must contain "N/A". 
  It must not contain the bare string "None".

test_earnings_flag_true_appears_in_prompt
  Call _build_user_prompt() with earnings_within_proximity=True. 
  Assert the output contains "earnings_within_proximity: True".

test_all_ratios_appear_in_prompt
  With valid fundamentals data, assert the prompt contains all 
  of: trailing_pe, free_cashflow, revenue_growth, gross_margins, 
  debt_to_equity.

─────────────────────────────────────────────
tests/test_researchers.py
─────────────────────────────────────────────

Mock _call_llm for all tests. Never call the Claude API.

test_bull_researcher_output_side_is_bull
  BullResearcher.analyze() returns ResearcherOutput with 
  side == "bull".

test_bear_researcher_output_side_is_bear
  BearResearcher.analyze() returns ResearcherOutput with 
  side == "bear".

test_conviction_clamped_above_10
  Mock LLM returning conviction=15. Output conviction must be 10.

test_conviction_clamped_below_1
  Mock LLM returning conviction=-3. Output conviction must be 1.

test_hold_days_clamped_below_3
  Mock LLM returning suggested_hold_days=0. Output must be 3.

test_hold_days_clamped_above_10
  Mock LLM returning suggested_hold_days=20. Output must be 10.

test_bear_researcher_maps_bull_rebuttal_to_rebuttal_field
  BearResearcher LLM response JSON contains key "bull_rebuttal". 
  Assert it is stored in output.rebuttal.

test_bull_researcher_maps_bear_rebuttal_to_rebuttal_field
  BullResearcher LLM response JSON contains key "bear_rebuttal". 
  Assert it is stored in output.rebuttal.

test_reasoning_stored_at_full_length
  Mock LLM returning a reasoning string of exactly 2000 chars. 
  Assert output.reasoning has length 2000 — never truncated.

test_invalid_json_does_not_raise
  Mock _call_llm to return "this is not valid json at all". 
  The agent must not raise. It must return a ResearcherOutput 
  with conviction=1 or a clearly degraded fallback — never crash.

test_missing_conviction_key_does_not_raise
  Mock LLM returning valid JSON but with the conviction key 
  omitted entirely. Must not raise — must return a safe default.

─────────────────────────────────────────────
FIXTURE FILES TO CREATE
─────────────────────────────────────────────

tests/fixtures/sample_snapshot.json
  A complete snapshot dict for AAPL, trade_date 2024-03-15.
  ohlcv_today date must be 2024-03-14.
  ohlcv_5d must have 5 rows, all dated before 2024-03-15.
  ohlcv_20d must have 20 rows, all dated before 2024-03-15.
  news must have 3 articles with created_at before 
  09:30 ET 2024-03-15.
  All price values must be realistic (AAPL range ~170-180).

tests/fixtures/sample_news.json
  A list of 3 article dicts. Keys: headline, summary, url, 
  author, created_at, symbols. created_at in ISO8601 UTC.
  All timestamps before 2024-03-15T09:30:00-05:00.

─────────────────────────────────────────────
DEFINITION OF DONE
─────────────────────────────────────────────

Run the full suite and show me the output:

  pytest tests/ -v --tb=short

All tests must pass. Zero failures. Zero errors.

If a test fails:
  1. Fix the implementation first
  2. Only fix the test if it is provably wrong
  3. Never skip or xfail to force a pass
  4. Re-run until clean

Show me the final pytest output (last 30 lines minimum) and 
the total count: X passed, 0 failed, 0 errors.

─────────────────────────────────────────────
SESSION END PROTOCOL
─────────────────────────────────────────────

When all tests pass:
1. Show the pytest output (last 30 lines)
2. Report final count: X passed, 0 failed, 0 errors
3. List every file created or modified
4. List any implementation bugs discovered and fixed by tests
5. Update WALKTHROUGH.md — append a Step 10.5 section
6. Update CURRENT_TASK.md for Step 11 (Trader agent)
7. Update PROJECT_SPEC.md Section 26 to mark Step 10.5 complete