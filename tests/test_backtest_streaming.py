"""
test_backtest_streaming.py — Tests for backtest SSE streaming endpoint.

Tests the queue bridge, SSE endpoint, and concurrent backtest guard.
"""

from __future__ import annotations

import json
import queue
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


# Ensure alpaca mock modules exist before importing dashboard
def _ensure_alpaca_stubs() -> None:
    if "alpaca" in sys.modules:
        return
    alpaca = types.ModuleType("alpaca")
    alpaca_data = types.ModuleType("alpaca.data")
    alpaca_data_hist = types.ModuleType("alpaca.data.historical")
    alpaca_data_requests = types.ModuleType("alpaca.data.requests")
    alpaca_trading = types.ModuleType("alpaca.trading")
    alpaca_trading_client = types.ModuleType("alpaca.trading.client")
    alpaca_trading_enums = types.ModuleType("alpaca.trading.enums")
    alpaca_trading_requests = types.ModuleType("alpaca.trading.requests")

    alpaca_data_hist.StockHistoricalDataClient = MagicMock
    alpaca_data_requests.StockLatestBarRequest = MagicMock
    alpaca_trading_client.TradingClient = MagicMock
    alpaca_trading_enums.OrderSide = MagicMock()
    alpaca_trading_enums.OrderSide.BUY = "buy"
    alpaca_trading_enums.OrderSide.SELL = "sell"
    alpaca_trading_enums.TimeInForce = MagicMock()
    alpaca_trading_enums.TimeInForce.DAY = "day"
    alpaca_trading_requests.MarketOrderRequest = MagicMock

    for name, mod in [
        ("alpaca", alpaca),
        ("alpaca.data", alpaca_data),
        ("alpaca.data.historical", alpaca_data_hist),
        ("alpaca.data.requests", alpaca_data_requests),
        ("alpaca.trading", alpaca_trading),
        ("alpaca.trading.client", alpaca_trading_client),
        ("alpaca.trading.enums", alpaca_trading_enums),
        ("alpaca.trading.requests", alpaca_trading_requests),
    ]:
        sys.modules.setdefault(name, mod)

_ensure_alpaca_stubs()

import os
os.environ["DISABLE_SCHEDULER"] = "1"

from fastapi.testclient import TestClient
from db.db import init_db
import dashboard.main as dashboard_mod
from dashboard.main import app, _backtest_status


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _isolate_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point all DB access to fresh temp databases for every test.

    Both paper (DB_PATH) and backtest (BACKTEST_DB_PATH) are isolated so
    _start_backtest() and get_interrupted_backtest_run() hit the same DB.
    """
    db_path = tmp_path / "test.db"
    bt_db_path = tmp_path / "test_backtest.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("BACKTEST_DB_PATH", str(bt_db_path))
    import db.db as _db
    _db._DEFAULT_DB_PATH = db_path
    import dashboard.main as _main
    _main._DEFAULT_DB_PATH = db_path
    init_db(db_path)
    from db.db import init_backtest_db
    init_backtest_db(bt_db_path)
    return db_path


@pytest.fixture(autouse=True)
def _reset_backtest_state():
    """Reset backtest state before each test."""
    _backtest_status["running"] = False
    _backtest_status["result"] = None
    _backtest_status["error"] = None
    dashboard_mod._backtest_queue = None
    yield
    _backtest_status["running"] = False
    _backtest_status["result"] = None
    _backtest_status["error"] = None
    dashboard_mod._backtest_queue = None


@pytest.fixture
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestBacktestStreamEndpoint:
    def test_stream_content_type(self, client: TestClient) -> None:
        """SSE endpoint returns text/event-stream content type."""
        # Pre-fill a queue so the endpoint has something to return
        q = queue.Queue(maxsize=10)
        q.put({"type": "__done__"})
        dashboard_mod._backtest_queue = q

        resp = client.get("/api/backtest/stream")
        assert "text/event-stream" in resp.headers["content-type"]

    def test_stream_no_backtest_returns_error(self, client: TestClient) -> None:
        """When no backtest is running, stream returns an error event."""
        dashboard_mod._backtest_queue = None

        resp = client.get("/api/backtest/stream")
        lines = resp.text.strip().split("\n")
        data_line = [l for l in lines if l.startswith("data: ")][0]
        event = json.loads(data_line[6:])
        assert event["type"] == "error"
        assert "No backtest running" in event["error"]

    def test_stream_sentinel_ends_stream(self, client: TestClient) -> None:
        """Queue sentinel __done__ causes stream_end event and closes."""
        q = queue.Queue(maxsize=10)
        q.put({"type": "day_complete", "day_index": 0, "total_days": 1,
               "date": "2024-01-08", "portfolio_value": 100000})
        q.put({"type": "__done__"})
        dashboard_mod._backtest_queue = q

        resp = client.get("/api/backtest/stream")
        events = _parse_sse_events(resp.text)

        types = [e["type"] for e in events]
        assert "day_complete" in types
        assert "stream_end" in types


class TestBacktestConcurrency:
    def test_409_when_already_running(self, client: TestClient) -> None:
        """Second POST returns 409 when a backtest is already running."""
        _backtest_status["running"] = True
        resp = client.post(
            "/api/backtest/run",
            json={"split": "validate", "starting_capital": 1000},
        )
        assert resp.status_code == 409


class TestQueueBackpressure:
    def test_put_nowait_on_full_queue_does_not_block(self) -> None:
        """When queue is full, put_nowait drops the event without blocking."""
        q = queue.Queue(maxsize=1)
        q.put({"type": "first"})  # fill the queue

        # This simulates what _on_progress does
        try:
            q.put_nowait({"type": "dropped"})
        except queue.Full:
            pass  # expected — the event is dropped

        # Queue still has exactly 1 item
        assert q.qsize() == 1
        assert q.get()["type"] == "first"


class TestBacktestRunPersistence:
    """Tests for backtest_runs DB table and auto-restart logic."""

    def test_insert_and_finish_backtest_run(self, _isolate_db) -> None:
        """Insert a run, finish it, verify status change."""
        from db.db import insert_backtest_run, finish_backtest_run, get_interrupted_backtest_run
        run_id = insert_backtest_run(
            split="validate", starting_capital=5000.0,
            tickers=["AAPL", "MSFT"],
        )
        assert run_id > 0

        # While running, it should be found as interrupted
        interrupted = get_interrupted_backtest_run()
        assert interrupted is not None
        assert interrupted["id"] == run_id
        assert interrupted["split"] == "validate"
        assert interrupted["tickers"] == ["AAPL", "MSFT"]

        # After finishing, should no longer be interrupted
        finish_backtest_run(run_id, status="completed")
        assert get_interrupted_backtest_run() is None

    def test_cancel_stale_runs(self, _isolate_db) -> None:
        """cancel_stale_backtest_runs marks running rows as interrupted."""
        from db.db import insert_backtest_run, cancel_stale_backtest_runs, get_interrupted_backtest_run
        insert_backtest_run(split="validate", starting_capital=1000.0)
        insert_backtest_run(split="train", starting_capital=2000.0)

        count = cancel_stale_backtest_runs()
        assert count == 2
        assert get_interrupted_backtest_run() is None  # no more 'running'

    def test_no_interrupted_run_returns_none(self, _isolate_db) -> None:
        """get_interrupted_backtest_run returns None when nothing is running."""
        from db.db import get_interrupted_backtest_run
        assert get_interrupted_backtest_run() is None

    def test_start_backtest_persists_run(self, _isolate_db, tmp_path) -> None:
        """_start_backtest() creates a DB record in the backtest DB."""
        import os
        from db.db import get_interrupted_backtest_run
        from dashboard.main import _start_backtest, BacktestRequest

        req = BacktestRequest(
            split="validate", starting_capital=5000.0,
            tickers=["AAPL", "GOOGL"],
        )
        run_id = _start_backtest(req)
        assert run_id is not None and run_id > 0

        # _start_backtest writes to BACKTEST_DB_PATH, not the paper DB
        bt_db_path = Path(os.environ["BACKTEST_DB_PATH"])
        interrupted = get_interrupted_backtest_run(db_path=bt_db_path)
        assert interrupted is not None
        assert interrupted["split"] == "validate"
        assert interrupted["starting_capital"] == 5000.0
        assert interrupted["tickers"] == ["AAPL", "GOOGL"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_sse_events(text: str) -> list[dict]:
    """Parse SSE text into a list of event dicts."""
    events = []
    for line in text.strip().split("\n"):
        if line.startswith("data: "):
            try:
                events.append(json.loads(line[6:]))
            except json.JSONDecodeError:
                pass
    return events
