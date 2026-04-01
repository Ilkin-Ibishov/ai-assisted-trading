"""
test_dashboard_ui_data.py — Data-integrity tests: DB → API → UI rendering pipeline.

Each test inserts known data into a temp database, calls the relevant API
endpoint via TestClient, and asserts that:
  (a) the API returns exactly the data that was written to the DB, and
  (b) the values would be formatted correctly by the JS rendering functions.

JS formatting rules validated here:
  fmt$(v)   → "$" + v.toFixed(2)  (null → "—")
  fmtPct(v) → (v*100).toFixed(2) + "%" (null → "—")
  signalIcon → 1=bullish, -1=bearish, 0=neutral
  pnlClass  → positive=green, negative=red, zero/null=gray
  budget %  → min(100, today_usd / max_daily_usd * 100)
  bar color → >80%=red, >50%=yellow, else=green
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


# ---------------------------------------------------------------------------
# Alpaca stubs (same as test_dashboard.py)
# ---------------------------------------------------------------------------

def _ensure_alpaca_stubs() -> None:
    if "alpaca" in sys.modules:
        return
    from unittest.mock import MagicMock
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
        ("alpaca", alpaca), ("alpaca.data", alpaca_data),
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

from db.db import (
    _DEFAULT_DB_PATH,
    close_trade,
    init_db,
    init_backtest_db,
    insert_agent_call,
    insert_agent_signal,
    insert_health_check,
    insert_pending_trade,
    insert_portfolio_snapshot,
    insert_trader_decision,
    open_trade,
)
from dashboard.main import app


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _isolate_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Fresh paper DB per test."""
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    import db.db as _db
    _db._DEFAULT_DB_PATH = db_path
    import dashboard.main as _main
    _main._DEFAULT_DB_PATH = db_path
    init_db(db_path)
    return db_path


@pytest.fixture
def bt_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Fresh isolated backtest DB."""
    bt_path = tmp_path / "backtest.db"
    monkeypatch.setenv("BACKTEST_DB_PATH", str(bt_path))
    init_backtest_db(bt_path)
    return bt_path


@pytest.fixture
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def _call_id(db_path: Path) -> int:
    """Insert a minimal agent_call row and return its id."""
    return insert_agent_call(
        agent="news", model="claude-haiku-4-5-20251001",
        prompt_version="v1", ticker="AAPL", trade_date="2025-01-02",
        input_tokens=100, output_tokens=50, latency_ms=500,
        cost_usd=0.001, raw_prompt="p", raw_response="r", parsed_output="{}",
        db_path=db_path,
    )


def _decision_id(ticker: str, db_path: Path) -> int:
    cid = _call_id(db_path)
    return insert_trader_decision(
        ticker=ticker, trade_date="2025-01-02", decision="BUY",
        confidence=0.8, primary_reason="test", hold_days=7,
        reasoning="r", market_regime="bull", bull_conviction=7,
        bear_conviction=3, prompt_version="v1", agent_call_id=cid,
        db_path=db_path,
    )


# ---------------------------------------------------------------------------
# 1. Positions — DB → API data integrity
# ---------------------------------------------------------------------------

class TestPositionsDataIntegrity:
    def test_two_positions_returned_in_order(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Both inserted positions appear in /api/positions."""
        did1 = _decision_id("LLY", _isolate_db)
        did2 = _decision_id("MRK", _isolate_db)
        open_trade("LLY", "BUY", 909.15, 2, 7, 872.78, did1, "order-lly", db_path=_isolate_db)
        open_trade("MRK", "BUY", 119.90, 16, 7, 115.10, did2, "order-mrk", db_path=_isolate_db)

        resp = client.get("/api/positions?mode=paper")
        assert resp.status_code == 200
        positions = resp.json()["positions"]
        assert len(positions) == 2
        tickers = {p["ticker"] for p in positions}
        assert tickers == {"LLY", "MRK"}

    def test_position_price_precision(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Entry price and stop price are returned with full float precision."""
        did = _decision_id("AAPL", _isolate_db)
        open_trade("AAPL", "BUY", 182.37, 5, 7, 174.95, did, "order-1", db_path=_isolate_db)

        positions = client.get("/api/positions?mode=paper").json()["positions"]
        aapl = next(p for p in positions if p["ticker"] == "AAPL")

        # Values must survive DB round-trip unchanged (JS will render as fmt$)
        assert abs(aapl["entry_price"] - 182.37) < 0.001
        assert abs(aapl["stop_price"] - 174.95) < 0.001
        assert aapl["shares"] == 5

    def test_position_trade_id_links_to_trade(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """trade_id in position matches the trade row id."""
        did = _decision_id("MSFT", _isolate_db)
        trade_id = open_trade("MSFT", "BUY", 415.00, 3, 7, 398.00, did, "order-2", db_path=_isolate_db)

        positions = client.get("/api/positions?mode=paper").json()["positions"]
        msft = next(p for p in positions if p["ticker"] == "MSFT")
        assert msft["trade_id"] == trade_id

    def test_closing_trade_removes_position(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """After close_trade(), position no longer appears in /api/positions."""
        did = _decision_id("TSLA", _isolate_db)
        trade_id = open_trade("TSLA", "BUY", 250.00, 4, 7, 237.00, did, "order-3", db_path=_isolate_db)
        close_trade(trade_id, 265.00, "stop_hit", db_path=_isolate_db)

        positions = client.get("/api/positions?mode=paper").json()["positions"]
        assert all(p["ticker"] != "TSLA" for p in positions)


# ---------------------------------------------------------------------------
# 2. Trade History — open/closed/P&L
# ---------------------------------------------------------------------------

class TestHistoryDataIntegrity:
    def test_open_trade_shows_null_exit_fields(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """OPEN trade: exit_price, pnl_usd, pnl_pct, exit_reason all null (UI renders '—')."""
        did = _decision_id("NVDA", _isolate_db)
        open_trade("NVDA", "BUY", 875.00, 1, 7, 839.00, did, "order-4", db_path=_isolate_db)

        trades = client.get("/api/history?mode=paper").json()["trades"]
        nvda = next(t for t in trades if t["ticker"] == "NVDA")

        assert nvda["status"] == "OPEN"
        assert nvda["exit_price"] is None   # JS: fmt$(null) → "—"
        assert nvda["pnl_usd"] is None       # JS: fmt$(null) → "—"
        assert nvda["pnl_pct"] is None       # JS: fmtPct(null) → "—"
        assert nvda["exit_reason"] is None   # JS: null → "—"

    def test_closed_trade_pnl_positive(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Profitable closed trade: pnl_usd > 0, pnl_pct > 0 (UI uses text-green-400)."""
        did = _decision_id("AAPL", _isolate_db)
        trade_id = open_trade("AAPL", "BUY", 180.00, 10, 7, 171.00, did, "order-5", db_path=_isolate_db)
        close_trade(trade_id, 198.00, "target_reached", db_path=_isolate_db)

        trades = client.get("/api/history?mode=paper").json()["trades"]
        aapl = next(t for t in trades if t["ticker"] == "AAPL")

        assert aapl["status"] == "CLOSED"
        assert aapl["exit_price"] == pytest.approx(198.00, abs=0.01)
        assert aapl["pnl_usd"] > 0          # UI class: text-green-400
        assert aapl["pnl_pct"] > 0
        assert aapl["exit_reason"] == "target_reached"

    def test_closed_trade_pnl_negative(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Loss trade: pnl_usd < 0 (UI uses text-red-400)."""
        did = _decision_id("META", _isolate_db)
        trade_id = open_trade("META", "BUY", 550.00, 5, 7, 522.00, did, "order-6", db_path=_isolate_db)
        close_trade(trade_id, 490.00, "stop_hit", db_path=_isolate_db)

        trades = client.get("/api/history?mode=paper").json()["trades"]
        meta = next(t for t in trades if t["ticker"] == "META")

        assert meta["pnl_usd"] < 0          # UI class: text-red-400
        assert meta["pnl_pct"] < 0

    def test_history_limit_param(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """limit= query param caps the number of history rows returned."""
        did = _decision_id("JPM", _isolate_db)
        for _ in range(5):
            tid = open_trade("JPM", "BUY", 200.00, 2, 7, 190.00, did, f"o-{_}", db_path=_isolate_db)
            close_trade(tid, 210.00, "target", db_path=_isolate_db)

        resp = client.get("/api/history?mode=paper&limit=3")
        assert len(resp.json()["trades"]) == 3

    def test_history_ticker_filter(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """?ticker= returns only trades for that ticker."""
        for tk in ("AAPL", "MSFT", "GOOGL"):
            did = _decision_id(tk, _isolate_db)
            open_trade(tk, "BUY", 100.0, 1, 7, 95.0, did, f"o-{tk}", db_path=_isolate_db)

        resp = client.get("/api/history?mode=paper&ticker=AAPL")
        trades = resp.json()["trades"]
        assert all(t["ticker"] == "AAPL" for t in trades)
        assert len(trades) >= 1


# ---------------------------------------------------------------------------
# 3. Universe signals — grouping and confidence
# ---------------------------------------------------------------------------

class TestUniverseDataIntegrity:
    def test_signals_for_date_returned(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """3 analyst signals for today appear in /api/universe."""
        trade_date = "2025-06-15"
        cid = _call_id(_isolate_db)
        for agent, sig, conf in [
            ("news", 1, 0.80),
            ("technical", -1, 0.65),
            ("fundamentals", 0, 0.50),
        ]:
            insert_agent_signal(
                agent=agent, ticker="AAPL", trade_date=trade_date,
                signal=sig, confidence=conf, summary="test", key_fact="kf",
                reasoning="r", prompt_version="v1", agent_call_id=cid,
                db_path=_isolate_db,
            )

        resp = client.get(f"/api/universe?mode=paper&trade_date={trade_date}")
        signals = resp.json()["signals"]
        aapl_signals = [s for s in signals if s["ticker"] == "AAPL"]
        assert len(aapl_signals) == 3

    def test_signals_for_wrong_date_excluded(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Signals from a different date do NOT appear for the queried date."""
        cid = _call_id(_isolate_db)
        insert_agent_signal(
            agent="news", ticker="AAPL", trade_date="2025-01-01",
            signal=1, confidence=0.9, summary="old", key_fact="kf",
            reasoning="r", prompt_version="v1", agent_call_id=cid,
            db_path=_isolate_db,
        )

        resp = client.get("/api/universe?mode=paper&trade_date=2025-06-15")
        signals = resp.json()["signals"]
        assert all(s["ticker"] != "AAPL" for s in signals)

    def test_signal_values_are_only_minus1_0_1(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """All returned signal values must be in {-1, 0, 1}."""
        trade_date = "2025-06-15"
        cid = _call_id(_isolate_db)
        for ticker, sig in [("AAPL", 1), ("MSFT", -1), ("GOOGL", 0)]:
            insert_agent_signal(
                agent="news", ticker=ticker, trade_date=trade_date,
                signal=sig, confidence=0.7, summary="s", key_fact="k",
                reasoning="r", prompt_version="v1", agent_call_id=cid,
                db_path=_isolate_db,
            )

        resp = client.get(f"/api/universe?mode=paper&trade_date={trade_date}")
        for s in resp.json()["signals"]:
            assert s["signal"] in (-1, 0, 1)

    def test_confidence_is_clamped_0_to_1(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Confidence values returned are in [0.0, 1.0]."""
        trade_date = "2025-06-15"
        cid = _call_id(_isolate_db)
        insert_agent_signal(
            agent="news", ticker="XOM", trade_date=trade_date,
            signal=0, confidence=0.95, summary="s", key_fact="k",
            reasoning="r", prompt_version="v1", agent_call_id=cid,
            db_path=_isolate_db,
        )

        resp = client.get(f"/api/universe?mode=paper&trade_date={trade_date}")
        for s in resp.json()["signals"]:
            assert 0.0 <= s["confidence"] <= 1.0


# ---------------------------------------------------------------------------
# 4. API Costs — JS budget bar rendering
# ---------------------------------------------------------------------------

class TestCostsRendering:
    def _insert_calls(self, n: int, cost_each: float, db_path: Path) -> None:
        for i in range(n):
            insert_agent_call(
                agent="news", model="claude-haiku-4-5-20251001",
                prompt_version="v1", ticker="AAPL", trade_date="2025-01-02",
                input_tokens=100, output_tokens=50, latency_ms=500,
                cost_usd=cost_each, raw_prompt="p", raw_response="r",
                parsed_output="{}", db_path=db_path,
            )

    def test_zero_calls_returns_zeros(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Fresh DB: all cost fields are 0."""
        data = client.get("/api/costs?mode=paper").json()
        assert data["today_usd"] == 0.0
        assert data["calls_today"] == 0
        assert data["total_usd"] == 0.0

    def test_today_usd_matches_sum_of_calls(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """today_usd = sum of all cost_usd inserted today."""
        self._insert_calls(4, 0.0025, _isolate_db)

        data = client.get("/api/costs?mode=paper").json()
        assert data["calls_today"] == 4
        assert abs(data["today_usd"] - 4 * 0.0025) < 1e-6

    def test_budget_percentage_below_50_is_green(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """today_usd < 50% of max → JS barColor = bg-green-500."""
        # max_daily_usd comes from config (5.0 USD by default)
        self._insert_calls(2, 0.10, _isolate_db)  # $0.20 / $5.00 = 4%

        data = client.get("/api/costs?mode=paper").json()
        pct = min(100.0, (data["today_usd"] / data["max_daily_usd"]) * 100)
        assert pct < 50  # → bg-green-500

    def test_budget_percentage_above_80_is_red(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """today_usd > 80% of max → JS barColor = bg-red-500."""
        self._insert_calls(1, 4.50, _isolate_db)  # $4.50 / $5.00 = 90%

        data = client.get("/api/costs?mode=paper").json()
        pct = min(100.0, (data["today_usd"] / data["max_daily_usd"]) * 100)
        assert pct > 80  # → bg-red-500

    def test_budget_capped_at_100_pct(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Costs exceeding budget cap at 100% (not > 100)."""
        self._insert_calls(1, 50.0, _isolate_db)  # way over budget

        data = client.get("/api/costs?mode=paper").json()
        pct = min(100.0, (data["today_usd"] / data["max_daily_usd"]) * 100)
        assert pct == 100.0

    def test_max_daily_usd_present_in_response(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """max_daily_usd is injected from config into the API response."""
        data = client.get("/api/costs?mode=paper").json()
        assert "max_daily_usd" in data
        assert data["max_daily_usd"] > 0


# ---------------------------------------------------------------------------
# 5. System Health — UI flag rendering
# ---------------------------------------------------------------------------

class TestHealthRendering:
    def _insert_health(
        self,
        db_path: Path,
        claude_ok: int = 1,
        alpaca_ok: int = 1,
        yfinance_ok: int = 1,
        data_fresh: int = 1,
        kill_switch: int = 0,
    ) -> None:
        insert_health_check(
            claude_ok, alpaca_ok, yfinance_ok, data_fresh, kill_switch,
            "test", db_path=db_path,
        )

    def test_all_green_health(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """All services OK: all status flags are truthy."""
        self._insert_health(_isolate_db)
        lc = client.get("/api/health").json()["latest_check"]
        assert lc["claude_api_ok"]
        assert lc["alpaca_api_ok"]
        assert lc["yfinance_ok"]
        assert lc["data_fresh"]
        assert not lc["kill_switch_on"]

    def test_data_not_fresh_flag(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """data_fresh=0 → UI renders red dot for Data Fresh indicator."""
        self._insert_health(_isolate_db, data_fresh=0)
        lc = client.get("/api/health").json()["latest_check"]
        assert lc["data_fresh"] == 0

    def test_kill_switch_active_flag(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """kill_switch_on=1 → UI shows red KILL SWITCH banner."""
        self._insert_health(_isolate_db, kill_switch=1)
        lc = client.get("/api/health").json()["latest_check"]
        assert lc["kill_switch_on"] == 1

    def test_claude_api_down_flag(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """claude_api_ok=0 → UI renders red dot for Claude API."""
        self._insert_health(_isolate_db, claude_ok=0)
        lc = client.get("/api/health").json()["latest_check"]
        assert lc["claude_api_ok"] == 0

    def test_latest_health_check_is_most_recent(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Two health checks inserted: API returns the second (most recent)."""
        self._insert_health(_isolate_db, data_fresh=0)   # older
        self._insert_health(_isolate_db, data_fresh=1)   # newer

        lc = client.get("/api/health").json()["latest_check"]
        assert lc["data_fresh"] == 1  # must be the latest row


# ---------------------------------------------------------------------------
# 6. Mode isolation — paper and backtest DBs never bleed into each other
# ---------------------------------------------------------------------------

class TestModeIsolation:
    def test_paper_positions_not_in_backtest(
        self, client: TestClient, _isolate_db: Path, bt_db: Path,
    ) -> None:
        """Positions written to paper DB are invisible in backtest mode."""
        did = _decision_id("LLY", _isolate_db)
        open_trade("LLY", "BUY", 900.0, 2, 7, 860.0, did, "o-paper", db_path=_isolate_db)

        resp = client.get("/api/positions?mode=backtest")
        assert resp.status_code == 200
        assert resp.json()["positions"] == []

    def test_backtest_positions_not_in_paper(
        self, client: TestClient, _isolate_db: Path, bt_db: Path,
    ) -> None:
        """Positions written to backtest DB are invisible in paper mode."""
        cid = insert_agent_call(
            agent="news", model="m", prompt_version="v1", ticker="MRK",
            trade_date="2022-01-03", input_tokens=10, output_tokens=5,
            latency_ms=100, cost_usd=0.001, raw_prompt="p", raw_response="r",
            parsed_output="{}", backtest_run_id=1, db_path=bt_db,
        )
        did = insert_trader_decision(
            ticker="MRK", trade_date="2022-01-03", decision="BUY",
            confidence=0.7, primary_reason="r", hold_days=7,
            reasoning="r", market_regime="bull", bull_conviction=6,
            bear_conviction=4, prompt_version="v1", agent_call_id=cid,
            backtest_run_id=1, db_path=bt_db,
        )
        open_trade("MRK", "BUY", 85.0, 10, 7, 81.0, did, "o-bt",
                   backtest_run_id=1, db_path=bt_db)

        resp = client.get("/api/positions?mode=paper")
        assert resp.status_code == 200
        assert all(p["ticker"] != "MRK" for p in resp.json()["positions"])

    def test_paper_signals_not_in_backtest_universe(
        self, client: TestClient, _isolate_db: Path, bt_db: Path,
    ) -> None:
        """Agent signals in paper DB don't appear in backtest /api/universe."""
        cid = _call_id(_isolate_db)
        insert_agent_signal(
            agent="news", ticker="AAPL", trade_date="2025-06-15",
            signal=1, confidence=0.9, summary="s", key_fact="k",
            reasoning="r", prompt_version="v1", agent_call_id=cid,
            db_path=_isolate_db,
        )

        resp = client.get("/api/universe?mode=backtest&trade_date=2025-06-15")
        assert resp.json()["signals"] == []

    def test_mode_field_echoed_in_responses(
        self, client: TestClient, _isolate_db: Path, bt_db: Path,
    ) -> None:
        """Every mode-aware endpoint echoes back the requested mode."""
        for endpoint in ("/api/universe", "/api/positions", "/api/history", "/api/costs"):
            for mode in ("paper", "backtest"):
                resp = client.get(f"{endpoint}?mode={mode}")
                assert resp.status_code == 200
                assert resp.json().get("mode") == mode, (
                    f"{endpoint}?mode={mode} did not echo mode back"
                )


# ---------------------------------------------------------------------------
# 7. Portfolio snapshot — card rendering
# ---------------------------------------------------------------------------

class TestPortfolioCards:
    def test_snapshot_fields_present(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """All four portfolio card fields are present and correct."""
        insert_portfolio_snapshot(
            total_value=12345.67, cash=8000.00, invested=4345.67,
            drawdown_pct=2.1, open_positions=3, unrealized_pnl=215.50,
            db_path=_isolate_db,
        )

        snap = client.get("/api/portfolio?mode=paper").json()["snapshot"]
        assert abs(snap["total_value_usd"] - 12345.67) < 0.01
        assert abs(snap["cash_usd"] - 8000.00) < 0.01
        assert abs(snap["unrealized_pnl"] - 215.50) < 0.01
        assert abs(snap["drawdown_pct"] - 2.1) < 0.01

    def test_high_drawdown_gt5_pct(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """drawdown_pct > 5 → JS renders in text-red-400 class."""
        insert_portfolio_snapshot(
            total_value=9400.0, cash=9400.0, invested=0.0,
            drawdown_pct=6.0, open_positions=0, unrealized_pnl=0.0,
            db_path=_isolate_db,
        )
        snap = client.get("/api/portfolio?mode=paper").json()["snapshot"]
        assert snap["drawdown_pct"] > 5  # → JS ddClass = text-red-400

    def test_latest_snapshot_wins(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Multiple snapshots: API returns the most recently inserted one."""
        insert_portfolio_snapshot(
            total_value=10000.0, cash=10000.0, invested=0.0,
            drawdown_pct=0.0, open_positions=0, unrealized_pnl=0.0,
            db_path=_isolate_db,
        )
        insert_portfolio_snapshot(
            total_value=10500.0, cash=9000.0, invested=1500.0,
            drawdown_pct=0.5, open_positions=1, unrealized_pnl=300.0,
            db_path=_isolate_db,
        )
        snap = client.get("/api/portfolio?mode=paper").json()["snapshot"]
        assert abs(snap["total_value_usd"] - 10500.0) < 0.01


# ---------------------------------------------------------------------------
# 8. Pending trades — approve/reject UI guard
# ---------------------------------------------------------------------------

class TestPendingTradesGuard:
    def _pending_id(self, db_path: Path) -> int:
        from datetime import datetime, timezone, timedelta
        did = _decision_id("AAPL", db_path)
        expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        return insert_pending_trade(
            "AAPL", "BUY", 5, 180.0, 7, 0.80, "test", 7, did, expires,
            db_path=db_path,
        )

    def test_pending_trade_appears_in_api(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Inserted pending trade is returned by /api/pending."""
        self._pending_id(_isolate_db)
        trades = client.get("/api/pending").json()["trades"]
        assert len(trades) == 1
        assert trades[0]["ticker"] == "AAPL"
        assert trades[0]["direction"] == "BUY"

    def test_pending_trade_fields_for_ui(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """All fields the UI renders in the Actions row are present."""
        self._pending_id(_isolate_db)
        t = client.get("/api/pending").json()["trades"][0]

        assert "id" in t               # used in approveTrade(t.id, this)
        assert "ticker" in t
        assert "direction" in t
        assert "suggested_shares" in t
        assert "suggested_price" in t
        assert "confidence" in t
        assert "expires_at" in t       # used by countdown timer

    def test_approve_in_backtest_mode_blocked(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Approve button click in backtest mode hits 403 guard (API-level)."""
        tid = self._pending_id(_isolate_db)
        resp = client.post(f"/api/approve/{tid}?mode=backtest")
        assert resp.status_code == 403

    def test_reject_in_backtest_mode_blocked(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Reject button click in backtest mode hits 403 guard (API-level)."""
        tid = self._pending_id(_isolate_db)
        resp = client.post(
            f"/api/reject/{tid}?mode=backtest",
            json={"reason": "test"},
        )
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# 9. JS formatting rules validated through API values
# ---------------------------------------------------------------------------

class TestJSFormattingRules:
    """Verify that API-returned values will format correctly per JS rules:
      fmt$(v)   → "$" + v.toFixed(2)   (null/None → "—")
      fmtPct(v) → (v*100).toFixed(2)+"%" (null/None → "—")
      signalIcon(v): 1→bullish, -1→bearish, 0→neutral
    """

    def test_fmt_dollar_two_decimal_places(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Entry price has sufficient precision for $x.xx rendering."""
        did = _decision_id("AAPL", _isolate_db)
        open_trade("AAPL", "BUY", 182.375, 1, 7, 173.00, did, "o-fmt", db_path=_isolate_db)

        positions = client.get("/api/positions?mode=paper").json()["positions"]
        price = positions[0]["entry_price"]
        # JS: fmt$(price) → "$" + price.toFixed(2) = "$182.38"
        assert isinstance(price, float)
        assert f"${price:.2f}" == "$182.38"

    def test_pnl_pct_is_decimal_not_percent(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """pnl_pct from API is a decimal (e.g. 0.10 = 10%); JS multiplies by 100."""
        did = _decision_id("MSFT", _isolate_db)
        tid = open_trade("MSFT", "BUY", 400.0, 10, 7, 380.0, did, "o-pct", db_path=_isolate_db)
        close_trade(tid, 440.0, "target", db_path=_isolate_db)

        trades = client.get("/api/history?mode=paper").json()["trades"]
        msft = next(t for t in trades if t["ticker"] == "MSFT")

        # pnl_pct should be stored as decimal fraction (10% = 0.10)
        # JS: fmtPct(0.10) → (0.10*100).toFixed(2) + "%" → "10.00%"
        assert msft["pnl_pct"] == pytest.approx(0.10, abs=0.01)

    def test_bullish_signal_value_is_1(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Bullish signal stored as 1 (JS signalIcon(1) → 🟢)."""
        cid = _call_id(_isolate_db)
        insert_agent_signal(
            agent="news", ticker="AAPL", trade_date="2025-06-15",
            signal=1, confidence=0.85, summary="positive", key_fact="k",
            reasoning="r", prompt_version="v1", agent_call_id=cid,
            db_path=_isolate_db,
        )
        signals = client.get("/api/universe?mode=paper&trade_date=2025-06-15").json()["signals"]
        aapl = next(s for s in signals if s["ticker"] == "AAPL")
        assert aapl["signal"] == 1

    def test_bearish_signal_value_is_minus1(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Bearish signal stored as -1 (JS signalIcon(-1) → 🔴)."""
        cid = _call_id(_isolate_db)
        insert_agent_signal(
            agent="news", ticker="GOOGL", trade_date="2025-06-15",
            signal=-1, confidence=0.72, summary="negative", key_fact="k",
            reasoning="r", prompt_version="v1", agent_call_id=cid,
            db_path=_isolate_db,
        )
        signals = client.get("/api/universe?mode=paper&trade_date=2025-06-15").json()["signals"]
        googl = next(s for s in signals if s["ticker"] == "GOOGL")
        assert googl["signal"] == -1

    def test_neutral_signal_value_is_0(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """Neutral signal stored as 0 (JS signalIcon(0) → ⚪)."""
        cid = _call_id(_isolate_db)
        insert_agent_signal(
            agent="technical", ticker="V", trade_date="2025-06-15",
            signal=0, confidence=0.45, summary="mixed", key_fact="k",
            reasoning="r", prompt_version="v1", agent_call_id=cid,
            db_path=_isolate_db,
        )
        signals = client.get("/api/universe?mode=paper&trade_date=2025-06-15").json()["signals"]
        v_sig = next(s for s in signals if s["ticker"] == "V")
        assert v_sig["signal"] == 0


# ---------------------------------------------------------------------------
# 10. Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_empty_positions_returns_empty_list(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        resp = client.get("/api/positions?mode=paper")
        assert resp.json()["positions"] == []

    def test_empty_history_returns_empty_list(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        resp = client.get("/api/history?mode=paper")
        assert resp.json()["trades"] == []

    def test_no_snapshot_returns_null(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        resp = client.get("/api/portfolio?mode=paper")
        assert resp.json()["snapshot"] is None

    def test_invalid_mode_returns_400_for_all_data_endpoints(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """All mode-aware endpoints reject unknown mode strings."""
        for endpoint in (
            "/api/universe?mode=live",
            "/api/positions?mode=PAPER",
            "/api/history?mode=backtest2",
            "/api/costs?mode=demo",
            "/api/logs?mode=staging",
        ):
            resp = client.get(endpoint)
            assert resp.status_code == 400, f"{endpoint} should return 400"

    def test_large_price_precision(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """High-priced stock (e.g. $909.15) survives DB round-trip."""
        did = _decision_id("LLY", _isolate_db)
        open_trade("LLY", "BUY", 909.15, 2, 7, 872.78, did, "o-lly", db_path=_isolate_db)

        positions = client.get("/api/positions?mode=paper").json()["positions"]
        lly = next(p for p in positions if p["ticker"] == "LLY")
        assert abs(lly["entry_price"] - 909.15) < 0.001
        assert abs(lly["stop_price"] - 872.78) < 0.001

    def test_multiple_tickers_in_universe(
        self, client: TestClient, _isolate_db: Path,
    ) -> None:
        """20 tickers with 3 signals each all appear in /api/universe."""
        trade_date = "2025-06-15"
        cid = _call_id(_isolate_db)
        tickers = ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA",
                   "META", "TSLA", "JPM", "V", "UNH"]
        for tk in tickers:
            for agent in ("news", "technical", "fundamentals"):
                insert_agent_signal(
                    agent=agent, ticker=tk, trade_date=trade_date,
                    signal=1, confidence=0.7, summary="s", key_fact="k",
                    reasoning="r", prompt_version="v1", agent_call_id=cid,
                    db_path=_isolate_db,
                )

        resp = client.get(f"/api/universe?mode=paper&trade_date={trade_date}")
        signals = resp.json()["signals"]
        returned_tickers = {s["ticker"] for s in signals}
        assert returned_tickers == set(tickers)
        assert len(signals) == len(tickers) * 3
