# Test Framework Rules

## Framework and location
- Use **pytest only**. No unittest, no nose, no other framework.
- All test files go in `tests/`
- **Dashboard static JS:** `tests/test_dashboard_index_js_syntax.py` runs `node --check` on each inline `<script>` in `dashboard/static/index.html` when `node` is on `PATH`. In GitHub Actions (`setup-node`), failures block merge; locally without Node the syntax test is skipped.
- **CI (`.github/workflows/tests.yml`):** `pip install pytest` after `requirements.txt` (pytest is not a production dep); tests run as `python -m pytest tests/ -v --tb=short`.
- Never make real network calls in any test
- **`tests/test_execution.py`:** autouse fixture patches `execution.executor.send_alert` so trade-path executor tests do not ping Telegram when `.env` has real bot credentials (`test_telegram_bot.py` still exercises `send_alert` with mocked `telegram.Bot`)
- Mock at the boundary only: `_call_llm`, `yf.Ticker`, Alpaca clients
- Use `pytest monkeypatch` or `unittest.mock.patch` — no third-party mocking libraries
- Every mock LLM response must be a valid JSON string matching the exact output schema for that agent

## Files to create

| File | Purpose |
|------|---------|
| `tests/__init__.py` | Package init |
| `tests/conftest.py` | Shared fixtures (see `test-conftest.md`) |
| `tests/test_db.py` | Database tests (see `test-db.md`) |
| `tests/test_config.py` | Config tests (see `test-config.md`) |
| `tests/test_pipeline.py` | Pipeline/lookahead tests (see `test-pipeline.md`) |
| `tests/test_analysts.py` | Analyst agent tests (see `test-analysts.md`) |
| `tests/test_researchers.py` | Researcher agent tests (see `test-researchers.md`) |
| `tests/fixtures/__init__.py` | Fixtures package init |
| `tests/fixtures/sample_snapshot.json` | AAPL snapshot fixture (see `test-fixtures.md`) |
| `tests/fixtures/sample_news.json` | News articles fixture (see `test-fixtures.md`) |

## Implementation order

1. `conftest.py` + fixture JSON files (all tests depend on these)
2. `test_db.py` (simplest — no LLM mocking)
3. `test_config.py` (config loading — no LLM mocking)
4. `test_pipeline.py` (critical lookahead tests — no LLM mocking)
5. `test_analysts.py` (complex — requires LLM mocking)
6. `test_researchers.py` (complex — requires LLM mocking)
