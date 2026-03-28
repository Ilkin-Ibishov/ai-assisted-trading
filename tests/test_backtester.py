"""
test_backtester.py — Unit tests for the historical backtest engine.

Uses pipeline_fn dependency injection for all tests.
Never calls real agents or APIs.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backtest.backtester import (
    run_backtest,
    evaluate_targets,
    generate_trading_days,
    compute_sharpe_ratio,
    compute_max_drawdown,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_RISING_PRICES = {
    "2024-01-03": 168.0, "2024-01-04": 169.0, "2024-01-05": 170.0,
    "2024-01-08": 171.0, "2024-01-09": 172.0, "2024-01-10": 173.0,
    "2024-01-11": 174.0, "2024-01-12": 175.0,
}

_CRASHING_PRICES = {
    "2024-01-03": 168.0, "2024-01-04": 169.0, "2024-01-05": 170.0,
    "2024-01-08": 160.0, "2024-01-09": 159.0, "2024-01-10": 158.0,
    "2024-01-11": 157.0, "2024-01-12": 156.0,
}


def _make_ohlcv_df(prices: dict[str, float]) -> pd.DataFrame:
    dates = [pd.Timestamp(d) for d in sorted(prices.keys())]
    closes = [prices[d.strftime("%Y-%m-%d")] for d in dates]
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes,
         "close": closes, "volume": [50_000_000] * len(closes)},
        index=dates,
    )


def _test_config(**overrides) -> dict:
    cfg = {
        "universe": {"tickers": ["AAPL"]},
        "backtest": {
            "train_start": "2024-01-08", "train_end": "2024-01-12",
            "validate_start": "2024-01-08", "validate_end": "2024-01-12",
            "test_start": "2024-01-08", "test_end": "2024-01-12",
            "commission": 0.005,
        },
        "risk": {
            "max_position_pct": 0.05, "max_portfolio_exposure": 0.30,
            "stop_loss_pct": 0.04, "kill_switch_drawdown": 0.15,
            "earnings_proximity_days": 14, "earnings_size_reduction": 0.50,
            "min_conviction_to_trade": 5, "long_only": False,
        },
        "conviction_sizing": {
            "high_threshold": 8, "high_pct": 0.04,
            "medium_threshold": 6, "medium_pct": 0.02, "low_pct": 0.01,
        },
        "performance_targets": {
            "min_sharpe": 1.0, "max_drawdown": -0.15, "min_win_rate": 0.52,
        },
        "dashboard": {"auto_trade": False},
    }
    for key, val in overrides.items():
        if isinstance(val, dict) and key in cfg:
            cfg[key].update(val)
        else:
            cfg[key] = val
    return cfg


def _make_mock_pipeline(
    decision: str = "BUY",
    confidence: float = 0.72,
    hold_days: int = 5,
    approved: bool | None = None,
):
    """Return a callable matching the pipeline_fn signature."""
    if approved is None:
        approved = decision in ("BUY", "SELL")

    def _pipeline(ticker, trade_date, snapshot, regime, portfolio,
                  open_positions, *, agents=None, **kwargs):
        entry = snapshot.get("ohlcv_today", {}).get("close", 170.0)
        stop = round(entry * 0.96, 2) if decision == "BUY" else round(entry * 1.04, 2)
        return {
            "ticker": ticker, "trade_date": trade_date, "status": "complete",
            "decision": {
                "decision": decision, "confidence": confidence,
                "hold_days": hold_days, "primary_reason": "test",
                "reasoning": "test",
            },
            "risk": {
                "approved": approved,
                "rejection_reason": None if approved else "test",
                "approved_shares": 10 if approved else None,
                "stop_price": stop if approved else None,
                "notes": "test",
            },
        }
    return _pipeline


def _run_test_backtest(
    *, pipeline_fn, prices, snapshot_close=170.0,
    config_overrides=None, split="validate",
    on_progress=None,
):
    """Set up all mocks and run backtest."""
    cfg = _test_config(**(config_overrides or {}))
    ohlcv_df = _make_ohlcv_df(prices)

    def _snapshot(ticker, trade_date):
        return {
            "ticker": ticker, "trade_date": trade_date,
            "ohlcv_today": {"close": snapshot_close},
            "news": [],
        }

    with patch("backtest.backtester.load_config", return_value=cfg), \
         patch("backtest.backtester.get_daily_snapshot", side_effect=_snapshot), \
         patch("backtest.backtester.compute_market_regime", return_value="NEUTRAL"), \
         patch("backtest.backtester._create_agents", return_value={}), \
         patch("backtest.backtester.load_ohlcv", return_value=ohlcv_df):
        return run_backtest(
            split=split, pipeline_fn=pipeline_fn,
            on_progress=on_progress,
        )


# ═══════════════════════════════════════════════════════════════
# Determinism
# ═══════════════════════════════════════════════════════════════


def test_mock_pipeline_produces_deterministic_results():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    r1 = _run_test_backtest(pipeline_fn=pipeline, prices=_RISING_PRICES)
    r2 = _run_test_backtest(pipeline_fn=pipeline, prices=_RISING_PRICES)
    assert r1["metrics"]["total_return_pct"] == r2["metrics"]["total_return_pct"]
    assert r1["metrics"]["total_trades"] == r2["metrics"]["total_trades"]


# ═══════════════════════════════════════════════════════════════
# Portfolio exposure
# ═══════════════════════════════════════════════════════════════


def test_all_buy_signals_increases_portfolio_exposure():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=5)
    result = _run_test_backtest(pipeline_fn=pipeline, prices=_RISING_PRICES)
    assert result["metrics"]["total_trades"] >= 1


# ═══════════════════════════════════════════════════════════════
# Exit reasons
# ═══════════════════════════════════════════════════════════════


def test_stop_loss_exits_are_counted():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=10)
    result = _run_test_backtest(
        pipeline_fn=pipeline, prices=_CRASHING_PRICES, snapshot_close=170.0,
    )
    exits = [t["exit_reason"] for t in result["trades"]]
    assert "stop_loss" in exits


def test_hold_days_expiry_exits_are_counted():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    result = _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES, snapshot_close=170.0,
    )
    exits = [t["exit_reason"] for t in result["trades"]]
    has_hold_days = "hold_days" in exits or "backtest_end" in exits
    assert has_hold_days


# ═══════════════════════════════════════════════════════════════
# Metric types and bounds
# ═══════════════════════════════════════════════════════════════


def test_sharpe_ratio_is_float():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    result = _run_test_backtest(pipeline_fn=pipeline, prices=_RISING_PRICES)
    sr = result["metrics"]["sharpe_ratio"]
    assert isinstance(sr, float)
    assert not (sr != sr)  # not NaN


def test_max_drawdown_is_negative_or_zero():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    result = _run_test_backtest(pipeline_fn=pipeline, prices=_CRASHING_PRICES,
                                snapshot_close=170.0)
    assert result["metrics"]["max_drawdown_pct"] <= 0.0


def test_win_rate_between_0_and_1():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    result = _run_test_backtest(pipeline_fn=pipeline, prices=_RISING_PRICES)
    wr = result["metrics"]["win_rate"]
    assert 0.0 <= wr <= 1.0


# ═══════════════════════════════════════════════════════════════
# Commission impact
# ═══════════════════════════════════════════════════════════════


def test_commission_reduces_total_return():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)

    r_with = _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES,
        config_overrides={"backtest": {
            "validate_start": "2024-01-08", "validate_end": "2024-01-12",
            "commission": 0.005,
        }},
    )
    r_without = _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES,
        config_overrides={"backtest": {
            "validate_start": "2024-01-08", "validate_end": "2024-01-12",
            "commission": 0.0,
        }},
    )
    assert r_without["metrics"]["total_return_pct"] >= r_with["metrics"]["total_return_pct"]


# ═══════════════════════════════════════════════════════════════
# Target evaluation
# ═══════════════════════════════════════════════════════════════


def test_evaluate_targets_fails_on_bad_sharpe():
    bad = {"sharpe_ratio": 0.3, "max_drawdown_pct": -8.0, "win_rate": 0.55}
    targets = evaluate_targets(bad)
    assert targets["min_sharpe"]["pass"] is False
    assert targets["max_drawdown"]["pass"] is True
    assert targets["min_win_rate"]["pass"] is True


# ═══════════════════════════════════════════════════════════════
# All positions closed
# ═══════════════════════════════════════════════════════════════


def test_all_positions_closed_at_end():
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=100)
    result = _run_test_backtest(pipeline_fn=pipeline, prices=_RISING_PRICES)
    assert result["metrics"]["total_trades"] >= 1
    for trade in result["trades"]:
        assert "exit_date" in trade
        assert trade["exit_reason"] in ("hold_days", "stop_loss", "backtest_end")


# ═══════════════════════════════════════════════════════════════
# DB persistence
# ═══════════════════════════════════════════════════════════════


def test_trades_and_snapshots_written_to_db(tmp_path):
    """When logging.db_path is set, trades and portfolio_snapshots appear in SQLite."""
    import sqlite3
    from db.db import init_db as real_init_db

    db_file = tmp_path / "backtest_test.db"
    real_init_db(db_file)

    cfg = _test_config()
    cfg["logging"] = {"db_path": str(db_file)}

    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    ohlcv_df = _make_ohlcv_df(_RISING_PRICES)

    def _snapshot(ticker, trade_date):
        return {
            "ticker": ticker, "trade_date": trade_date,
            "ohlcv_today": {"close": 170.0}, "news": [],
        }

    with patch("backtest.backtester.load_config", return_value=cfg), \
         patch("backtest.backtester.get_daily_snapshot", side_effect=_snapshot), \
         patch("backtest.backtester.compute_market_regime", return_value="NEUTRAL"), \
         patch("backtest.backtester._create_agents", return_value={}), \
         patch("backtest.backtester.load_ohlcv", return_value=ohlcv_df):
        results = run_backtest(split="validate", pipeline_fn=pipeline)

    assert results["metrics"]["total_trades"] >= 1

    conn = sqlite3.connect(str(db_file))
    trade_rows = conn.execute("SELECT * FROM trades").fetchall()
    snapshot_rows = conn.execute("SELECT * FROM portfolio_snapshots").fetchall()
    conn.close()

    # At least one trade persisted (OPEN then CLOSED)
    assert len(trade_rows) >= 1
    closed = [r for r in trade_rows if r[3] == "CLOSED"]  # status column
    assert len(closed) >= 1, "Expected at least one CLOSED trade in SQLite"

    # One snapshot per trading day
    assert len(snapshot_rows) >= 1
    # Verify new columns are present and written
    conn2 = sqlite3.connect(str(db_file))
    conn2.row_factory = sqlite3.Row
    snap2 = dict(conn2.execute("SELECT * FROM portfolio_snapshots LIMIT 1").fetchone())
    conn2.close()
    assert "starting_capital" in snap2
    assert snap2["starting_capital"] == 100_000.0  # default starting capital


def test_trader_decision_id_propagated(tmp_path):
    """Verify trader_decision_id flows from pipeline result to trades table."""
    import sqlite3
    from db.db import init_db as real_init_db, insert_trader_decision

    db_file = tmp_path / "decision_id_test.db"
    real_init_db(db_file)

    # Insert a trader_decision row so the FK constraint is satisfied
    td_id = insert_trader_decision(
        ticker="AAPL", trade_date="2024-01-08", decision="BUY",
        confidence=0.72, primary_reason="test", hold_days=5,
        reasoning="test", market_regime="NEUTRAL",
        bull_conviction=8, bear_conviction=5,
        prompt_version="trader_v1", agent_call_id=None,
        db_path=db_file,
    )
    assert td_id > 0, "Failed to insert trader_decision"

    cfg = _test_config()
    cfg["logging"] = {"db_path": str(db_file)}

    def _pipeline_with_decision_id(
        ticker, trade_date, snapshot, regime, portfolio,
        open_positions, *, agents=None, **kwargs,
    ):
        entry = snapshot.get("ohlcv_today", {}).get("close", 170.0)
        return {
            "ticker": ticker, "trade_date": trade_date, "status": "complete",
            "decision": {
                "decision": "BUY", "confidence": 0.72,
                "hold_days": 5, "primary_reason": "test",
                "reasoning": "test",
            },
            "risk": {
                "approved": True,
                "rejection_reason": None,
                "approved_shares": 10,
                "stop_price": round(entry * 0.96, 2),
                "notes": "test",
            },
            "trader_decision_id": td_id,
        }

    ohlcv_df = _make_ohlcv_df(_RISING_PRICES)

    def _snapshot(ticker, trade_date):
        return {
            "ticker": ticker, "trade_date": trade_date,
            "ohlcv_today": {"close": 170.0}, "news": [],
        }

    with patch("backtest.backtester.load_config", return_value=cfg), \
         patch("backtest.backtester.get_daily_snapshot", side_effect=_snapshot), \
         patch("backtest.backtester.compute_market_regime", return_value="NEUTRAL"), \
         patch("backtest.backtester._create_agents", return_value={}), \
         patch("backtest.backtester.load_ohlcv", return_value=ohlcv_df):
        results = run_backtest(split="validate", pipeline_fn=_pipeline_with_decision_id)

    assert results["metrics"]["total_trades"] >= 1

    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    trades = conn.execute("SELECT * FROM trades").fetchall()
    conn.close()

    assert len(trades) >= 1
    for row in trades:
        assert row["trader_decision_id"] == td_id, (
            f"Expected trader_decision_id={td_id}, got {row['trader_decision_id']}"
        )


# ═══════════════════════════════════════════════════════════════
# on_progress callback tests
# ═══════════════════════════════════════════════════════════════


def test_on_progress_receives_all_event_types():
    """Callback receives backtest_started, day_complete, trade_opened,
    trade_closed, and backtest_complete events."""
    events = []
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES,
        on_progress=events.append,
    )
    types = {e["type"] for e in events}
    assert "backtest_started" in types
    assert "day_complete" in types
    assert "trade_opened" in types
    assert "trade_closed" in types
    assert "backtest_complete" in types


def test_on_progress_none_does_not_break():
    """Backtest works identically with on_progress=None (default)."""
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    result = _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES,
        on_progress=None,
    )
    assert result["metrics"]["total_trades"] >= 1
    assert len(result["equity_curve"]) > 0


def test_on_progress_day_count_matches():
    """Number of day_complete events equals days_processed."""
    events = []
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    result = _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES,
        on_progress=events.append,
    )
    day_events = [e for e in events if e["type"] == "day_complete"]
    assert len(day_events) == result["days_processed"]


def test_on_progress_callback_error_ignored():
    """A crashing callback does not kill the backtest."""
    def _bad_callback(event):
        raise RuntimeError("boom")

    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    result = _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES,
        on_progress=_bad_callback,
    )
    assert result["metrics"]["total_trades"] >= 1


def test_on_progress_trade_opened_fields():
    """trade_opened events contain expected fields."""
    events = []
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES,
        on_progress=events.append,
    )
    opened = [e for e in events if e["type"] == "trade_opened"]
    assert len(opened) >= 1
    for e in opened:
        assert "date" in e
        assert "ticker" in e
        assert "direction" in e
        assert "entry_price" in e
        assert "shares" in e
        assert "stop_price" in e


def test_on_progress_equity_matches_curve():
    """Equity points from day_complete events match result equity_curve."""
    events = []
    pipeline = _make_mock_pipeline(decision="BUY", hold_days=3)
    result = _run_test_backtest(
        pipeline_fn=pipeline, prices=_RISING_PRICES,
        on_progress=events.append,
    )
    day_events = [e for e in events if e["type"] == "day_complete"]
    event_points = [e["equity_point"] for e in day_events]
    assert event_points == result["equity_curve"]
