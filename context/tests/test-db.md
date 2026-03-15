# Database Tests — tests/test_db.py

Depends on: `conftest.py` (`tmp_db` fixture)
Source under test: `db/db.py`
Mocking: None required

## Tests (10)

### test_init_db_creates_all_tables
Call `init_db(tmp_db)`, query `sqlite_master` for `type="table"`,
assert all 9 table names present: `agent_calls`, `agent_signals`,
`researcher_outputs`, `trader_decisions`, `trades`, `positions`,
`portfolio_snapshots`, `prompt_versions`, `system_health`.

### test_insert_agent_call_returns_integer_id
Insert one `agent_call` row with realistic values.
Assert returned id is `int >= 1`.

### test_insert_agent_signal_foreign_key_stored
Insert an `agent_call`, use its id as `agent_call_id` when inserting
an `agent_signal`. Query the signal row back and assert `agent_call_id`
matches.

### test_open_and_close_trade_pnl_calculation
Open trade: `ticker=AAPL, direction=BUY, entry_price=100.0, shares=10`.
Close at `exit_price=104.0`.
Assert `pnl_pct ≈ 0.04` (within 0.001) and `pnl_usd ≈ 40.0`.

### test_close_trade_removes_from_positions
Open a trade, close it, call `get_open_positions()`,
assert AAPL is not present in the returned list.

### test_get_trade_history_respects_limit
Insert 5 trades, call `get_trade_history(limit=3)`,
assert exactly 3 rows returned.

### test_insert_portfolio_snapshot_stores_correctly
Call `insert_portfolio_snapshot(total_value=10000, cash=7000, invested=3000,
drawdown_pct=-0.02, open_positions=2)`.
Query the row back and assert all values match.

### test_estimate_cost_haiku_greater_than_zero
`estimate_cost("claude-haiku-4-5-20251001", 1000, 500)` returns `float > 0`.

### test_estimate_cost_sonnet_greater_than_haiku
For the same token counts, sonnet cost must be greater than haiku cost.

### test_no_exception_on_none_optional_fields
Call `insert_agent_call` with `None` for every optional field
(`raw_prompt`, `raw_response`, `parsed_output`, `cost_usd`, `latency_ms`).
Must not raise. Must return an `int`.
