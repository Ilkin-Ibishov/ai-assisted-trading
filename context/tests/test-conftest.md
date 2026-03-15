# Shared Fixtures — tests/conftest.py

All fixtures below must be available to every test file via pytest's conftest mechanism.

## tmp_db(tmp_path)

Initialises a fresh SQLite db in a temp directory using `db/db.py init_db()`.
Returns the `Path`. Use in all db tests — **never touch `db/trading.db`**.

## sample_snapshot()

Returns a dict matching the pipeline snapshot schema for ticker AAPL and
trade_date 2024-03-15. Load from `tests/fixtures/sample_snapshot.json`.
All dates in `ohlcv_today`, `ohlcv_5d`, `ohlcv_20d` must be strictly before
2024-03-15.

## sample_news()

Returns a list of 3 article dicts with keys: `headline`, `summary`, `url`,
`author`, `created_at`, `symbols`. `created_at` values must be before
09:30 ET on 2024-03-15. Load from `tests/fixtures/sample_news.json`.

## sample_ohlcv_df()

Returns a `pd.DataFrame` with 60 rows of realistic OHLCV data.
Columns: `open`, `high`, `low`, `close`, `volume`. DatetimeIndex.
Latest row dated 2024-03-14 (one day before trade_date).
Values must be realistic enough for RSI and SMA50 to compute to real
numbers (not NaN).

## mock_llm_response(valid_json: str)

A reusable pytest fixture that patches `_call_llm` to return a pre-built
`LLMResponse` object wrapping the given JSON string. Returns a factory
function — call it with a JSON string to get a monkeypatch context.

Every agent test session (10.5e, 10.5f) will need this — defined once in
`conftest.py` so it never gets duplicated across test files.

The returned `LLMResponse` must have realistic defaults:
- `raw_text`: the JSON string passed in
- `input_tokens`: 100
- `output_tokens`: 50
- `latency_ms`: 150.0
- `cost_usd`: 0.001
- `agent_call_id`: 1

## Dependencies

| Fixture | Depends on |
|---------|------------|
| `tmp_db` | `db.db.init_db` |
| `sample_snapshot` | `tests/fixtures/sample_snapshot.json` |
| `sample_news` | `tests/fixtures/sample_news.json` |
| `sample_ohlcv_df` | None (generated in-memory) |
| `mock_llm_response` | `agents.base.LLMResponse` |
