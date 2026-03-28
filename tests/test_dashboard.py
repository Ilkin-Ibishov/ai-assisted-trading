"""
test_dashboard.py — Tests for dashboard/main.py API endpoints.

Tier 1 (deployment-critical): new/remote-management endpoints tested in depth.
Existing endpoints: smoke tests (200 + valid JSON).

All DB access is either mocked or uses the tmp_db fixture.
"""

from __future__ import annotations

import json
import sys
import time
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

# Ensure alpaca mock modules exist before importing dashboard
# (dashboard imports executor which imports alpaca_broker)
# Uses setdefault + attributes to stay compatible with test_execution.py mocks.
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

from db.db import (
    init_db,
    insert_agent_signal,
    insert_health_check,
    insert_pending_trade,
    insert_portfolio_snapshot,
    insert_trader_decision,
    open_trade,
)

# We must set DISABLE_SCHEDULER=1 BEFORE importing the app
# so the startup event doesn't try to launch the real scheduler.
import os
os.environ["DISABLE_SCHEDULER"] = "1"

from fastapi.testclient import TestClient
from dashboard.main import app, _backtest_status


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _isolate_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point all DB access to a fresh temp database for every test."""
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    # Re-import to pick up the env var (db.py reads it at module level)
    import db.db as _db
    _db._DEFAULT_DB_PATH = db_path
    init_db(db_path)
    return db_path


@pytest.fixture
def client() -> TestClient:
    """FastAPI TestClient that doesn't trigger the startup event."""
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# 1. GET /health — Railway liveness probe
# ---------------------------------------------------------------------------


class TestHealth:
    def test_returns_200_ok(self, client: TestClient) -> None:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

    def test_returns_json_content_type(self, client: TestClient) -> None:
        resp = client.get("/health")
        assert "application/json" in resp.headers["content-type"]


# ---------------------------------------------------------------------------
# 2. GET /api/portfolio — portfolio snapshot
# ---------------------------------------------------------------------------


class TestPortfolio:
    def test_empty_db_returns_null_snapshot(self, client: TestClient) -> None:
        """Fresh deploy: no snapshots yet."""
        resp = client.get("/api/portfolio")
        assert resp.status_code == 200
        data = resp.json()
        assert data["snapshot"] is None

    def test_returns_latest_snapshot(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        insert_portfolio_snapshot(
            total_value=10000.0, cash=8000.0, invested=2000.0,
            drawdown_pct=1.5, open_positions=2,
            unrealized_pnl=150.0, db_path=_isolate_db,
        )
        insert_portfolio_snapshot(
            total_value=10500.0, cash=7500.0, invested=3000.0,
            drawdown_pct=0.5, open_positions=3,
            unrealized_pnl=300.0, db_path=_isolate_db,
        )
        resp = client.get("/api/portfolio")
        assert resp.status_code == 200
        snap = resp.json()["snapshot"]
        assert snap is not None
        # Should be the LATEST (second) snapshot
        assert snap["total_value_usd"] == 10500.0
        assert snap["cash_usd"] == 7500.0
        assert snap["unrealized_pnl"] == 300.0
        assert snap["drawdown_pct"] == 0.5


# ---------------------------------------------------------------------------
# 3. GET /api/scheduler/status
# ---------------------------------------------------------------------------


class TestSchedulerStatus:
    def test_scheduler_disabled_returns_not_alive(
        self, client: TestClient,
    ) -> None:
        """Scheduler is disabled in tests — alive should be False."""
        resp = client.get("/api/scheduler/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["alive"] is False
        assert isinstance(data["jobs"], list)

    def test_response_shape(self, client: TestClient) -> None:
        resp = client.get("/api/scheduler/status")
        data = resp.json()
        assert "alive" in data
        assert "jobs" in data
        assert isinstance(data["alive"], bool)


# ---------------------------------------------------------------------------
# 4. POST /api/backtest/run + GET /api/backtest/status
# ---------------------------------------------------------------------------


class TestBacktestAPI:
    @pytest.fixture(autouse=True)
    def _reset_status(self) -> None:
        """Reset backtest status between tests."""
        _backtest_status["running"] = False
        _backtest_status["result"] = None
        _backtest_status["error"] = None

    def test_status_idle_initially(self, client: TestClient) -> None:
        resp = client.get("/api/backtest/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["running"] is False
        assert data["result"] is None
        assert data["error"] is None

    def test_start_returns_started(self, client: TestClient) -> None:
        with patch("dashboard.main._execute_backtest"):
            resp = client.post(
                "/api/backtest/run",
                json={"split": "validate", "starting_capital": 2000},
            )
        assert resp.status_code == 200
        assert resp.json()["status"] == "started"

    def test_mutex_rejects_concurrent_run(self, client: TestClient) -> None:
        _backtest_status["running"] = True
        resp = client.post(
            "/api/backtest/run",
            json={"split": "validate"},
        )
        assert resp.status_code == 409
        assert "already running" in resp.json()["detail"].lower()

    def test_status_shows_running(self, client: TestClient) -> None:
        _backtest_status["running"] = True
        resp = client.get("/api/backtest/status")
        assert resp.json()["running"] is True

    def test_status_shows_result(self, client: TestClient) -> None:
        _backtest_status["result"] = {"total_trades": 42, "win_rate": 0.55}
        resp = client.get("/api/backtest/status")
        data = resp.json()
        assert data["running"] is False
        assert data["result"]["total_trades"] == 42

    def test_status_shows_error(self, client: TestClient) -> None:
        _backtest_status["error"] = "Something broke"
        resp = client.get("/api/backtest/status")
        data = resp.json()
        assert data["error"] == "Something broke"


# ---------------------------------------------------------------------------
# 5. GET /api/logs
# ---------------------------------------------------------------------------


class TestLogs:
    def test_missing_log_file_returns_empty(self, client: TestClient) -> None:
        """Fresh deploy: no log files exist yet."""
        resp = client.get("/api/logs?date=2099-01-01")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 0
        assert data["entries"] == []

    def test_reads_log_entries(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        monkeypatch.setenv("LOG_DIR", str(log_dir))

        log_file = log_dir / "2025-06-15.json"
        entries = [
            {"ts": "2025-06-15T09:00:00Z", "agent": "technical", "ticker": "AAPL"},
            {"ts": "2025-06-15T09:01:00Z", "agent": "news", "ticker": "MSFT"},
        ]
        log_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n",
            encoding="utf-8",
        )

        resp = client.get("/api/logs?date=2025-06-15&lines=50")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 2
        assert data["entries"][0]["agent"] == "technical"
        assert data["entries"][1]["ticker"] == "MSFT"

    def test_lines_param_limits_output(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        monkeypatch.setenv("LOG_DIR", str(log_dir))

        log_file = log_dir / "2025-06-15.json"
        lines = [json.dumps({"idx": i}) for i in range(20)]
        log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        resp = client.get("/api/logs?date=2025-06-15&lines=5")
        data = resp.json()
        assert data["count"] == 5
        # Should be the LAST 5 entries (tail behavior)
        assert data["entries"][0]["idx"] == 15

    def test_defaults_to_today(self, client: TestClient) -> None:
        """Calling without date param should not error."""
        resp = client.get("/api/logs")
        assert resp.status_code == 200
        assert "date" in resp.json()

    def test_malformed_json_lines_handled(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        monkeypatch.setenv("LOG_DIR", str(log_dir))

        log_file = log_dir / "2025-06-15.json"
        log_file.write_text(
            '{"good": true}\nthis is not json\n{"also_good": true}\n',
            encoding="utf-8",
        )

        resp = client.get("/api/logs?date=2025-06-15")
        data = resp.json()
        assert data["count"] == 3
        assert data["entries"][0]["good"] is True
        assert "raw" in data["entries"][1]  # malformed line stored as raw
        assert data["entries"][2]["also_good"] is True


# ---------------------------------------------------------------------------
# 6. Smoke tests — existing endpoints (200 + valid JSON)
# ---------------------------------------------------------------------------


class TestSmokeExistingEndpoints:
    """Basic smoke tests for pre-existing endpoints.

    These endpoints have been working in local dev. We only verify
    they return 200 and valid JSON on a fresh (empty) database.
    """

    def test_root_serves_html(self, client: TestClient) -> None:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "AI Trading Dashboard" in resp.text

    def test_api_universe(self, client: TestClient) -> None:
        resp = client.get("/api/universe")
        assert resp.status_code == 200
        data = resp.json()
        assert "trade_date" in data
        assert "signals" in data

    def test_api_universe_empty_db(self, client: TestClient) -> None:
        resp = client.get("/api/universe?trade_date=2024-01-01")
        assert resp.status_code == 200
        assert resp.json()["signals"] == []

    def test_api_ticker_detail(self, client: TestClient) -> None:
        resp = client.get("/api/ticker/AAPL")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ticker"] == "AAPL"

    def test_api_pending_empty(self, client: TestClient) -> None:
        resp = client.get("/api/pending")
        assert resp.status_code == 200
        assert resp.json()["trades"] == []

    def test_api_positions_empty(self, client: TestClient) -> None:
        resp = client.get("/api/positions")
        assert resp.status_code == 200
        assert resp.json()["positions"] == []

    def test_api_history_empty(self, client: TestClient) -> None:
        resp = client.get("/api/history")
        assert resp.status_code == 200
        assert resp.json()["trades"] == []

    def test_api_health(self, client: TestClient) -> None:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert "auto_trade" in data
        assert "broker" in data

    def test_api_costs(self, client: TestClient) -> None:
        resp = client.get("/api/costs")
        assert resp.status_code == 200
        data = resp.json()
        assert "today_usd" in data
        assert "max_daily_usd" in data

    def test_api_approve_nonexistent(self, client: TestClient) -> None:
        resp = client.post("/api/approve/9999")
        assert resp.status_code == 404

    def test_api_reject_nonexistent(self, client: TestClient) -> None:
        resp = client.post(
            "/api/reject/9999",
            json={"reason": "test"},
        )
        assert resp.status_code == 404
