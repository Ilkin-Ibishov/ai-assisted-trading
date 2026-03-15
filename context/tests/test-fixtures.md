# Test Fixture Files

## tests/fixtures/sample_snapshot.json

A complete snapshot dict for AAPL, trade_date 2024-03-15.

| Field | Constraint |
|-------|-----------|
| `ticker` | `"AAPL"` |
| `trade_date` | `"2024-03-15"` |
| `ohlcv_today.date` | `"2024-03-14"` (strictly before trade_date) |
| `ohlcv_5d` | 5 rows, all dated before 2024-03-15 |
| `ohlcv_20d` | 20 rows, all dated before 2024-03-15 |
| `news` | 3 articles with `created_at` before 09:30 ET 2024-03-15 |
| Price values | Realistic AAPL range ~170-180 |

## tests/fixtures/sample_news.json

A list of 3 article dicts.

| Key | Type | Constraint |
|-----|------|-----------|
| `headline` | str | Non-empty |
| `summary` | str | Non-empty |
| `url` | str | Valid URL format |
| `author` | str | Non-empty |
| `created_at` | str | ISO8601 UTC, before `2024-03-15T09:30:00-05:00` |
| `symbols` | list[str] | Contains `"AAPL"` |
