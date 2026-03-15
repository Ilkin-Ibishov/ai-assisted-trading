# Pipeline Tests — tests/test_pipeline.py

**THESE ARE THE MOST CRITICAL TESTS IN THE PROJECT.**
If any lookahead test fails, every backtest result is invalid.
Do not mock these — use the real `sample_snapshot` fixture.

Depends on: `conftest.py` (`sample_snapshot`, `sample_news` fixtures)
Source under test: `pipeline/pipeline.py`
Mocking: Only for `test_news_fetch_without_alpaca_keys_returns_empty_list`

## Tests (8)

### test_no_lookahead_in_ohlcv_today
`sample_snapshot()["ohlcv_today"]["date"]` must be strictly
less than `"2024-03-15"` as a string comparison.

### test_no_lookahead_in_5d_window
Every row in `sample_snapshot()["ohlcv_5d"]` must have
`row["date"] < "2024-03-15"`.

### test_no_lookahead_in_20d_window
Every row in `sample_snapshot()["ohlcv_20d"]` must have
`row["date"] < "2024-03-15"`.

### test_news_articles_before_market_open
Every article in `sample_news()` must have `created_at` before
09:30:00 ET on 2024-03-15. Parse `created_at` as datetime,
localise to ET, and assert.

### test_snapshot_has_all_required_keys
`sample_snapshot()` contains: `ticker`, `trade_date`, `ohlcv_today`,
`ohlcv_5d`, `ohlcv_20d`, `news`.

### test_ohlcv_today_has_all_price_fields
`ohlcv_today` contains: `date`, `open`, `high`, `low`, `close`, `volume`.
None of the numeric fields are `None` or `NaN`.

### test_ohlcv_5d_has_five_rows
`len(sample_snapshot()["ohlcv_5d"]) == 5`

### test_news_fetch_without_alpaca_keys_returns_empty_list
Temporarily clear `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` from
the environment. Call `fetch_news_for_day` for any ticker.
Assert it returns an empty list without raising.
