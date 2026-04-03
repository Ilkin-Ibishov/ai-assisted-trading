"""
test_db.py — Unit tests for db/db.py.

All tests use the tmp_db fixture (fresh SQLite in a temp directory).
No mocking required — these test real SQLite operations.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from db.db import (
    approve_pending_trade,
    close_trade,
    estimate_cost,
    expire_stale_pending_trades,
    get_cost_summary,
    get_latest_health_check,
    get_latest_snapshot,
    get_open_positions,
    get_parse_failure_rate,
    get_pending_trades,
    get_ticker_detail,
    get_today_signals,
    get_trade_history,
    init_db,
    insert_agent_call,
    insert_agent_signal,
    insert_blocked_signal,
    insert_health_check,
    insert_pending_trade,
    insert_portfolio_snapshot,
    insert_researcher_output,
    insert_trader_decision,
    open_trade,
    reject_pending_trade,
)

EXPECTED_TABLES = {
    "agent_calls",
    "agent_signals",
    "researcher_outputs",
    "trader_decisions",
    "trades",
    "positions",
    "portfolio_snapshots",
    "prompt_versions",
    "system_health",
    "blocked_signals",
}


def _query(db_path: Path, sql: str, params: tuple = ()) -> list[dict]:
    """Run a SELECT and return rows as dicts."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _insert_agent_call_helper(db_path: Path) -> int:
    """Insert a minimal agent_call row and return its id."""
    return insert_agent_call(
        agent="test_agent",
        model="claude-haiku-4-5-20251001",
        prompt_version="test_v1",
        ticker="AAPL",
        trade_date="2024-03-15",
        input_tokens=100,
        output_tokens=50,
        latency_ms=500,
        cost_usd=0.001,
        raw_prompt="test prompt",
        raw_response='{"signal": 1}',
        parsed_output='{"signal": 1}',
        db_path=db_path,
    )


def _insert_trader_decision_helper(db_path: Path, agent_call_id: int) -> int:
    """Insert a minimal trader_decision row and return its id."""
    return insert_trader_decision(
        ticker="AAPL",
        trade_date="2024-03-15",
        decision="BUY",
        confidence=0.8,
        primary_reason="Strong momentum",
        hold_days=5,
        reasoning="Test reasoning",
        market_regime="BULL",
        bull_conviction=8,
        bear_conviction=3,
        prompt_version="trader_v1",
        agent_call_id=agent_call_id,
        db_path=db_path,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_init_db_creates_all_tables(tmp_db):
    rows = _query(tmp_db, "SELECT name FROM sqlite_master WHERE type='table'")
    table_names = {r["name"] for r in rows}
    assert EXPECTED_TABLES.issubset(table_names), (
        f"Missing tables: {EXPECTED_TABLES - table_names}"
    )


def test_insert_agent_call_returns_integer_id(tmp_db):
    row_id = _insert_agent_call_helper(tmp_db)
    assert isinstance(row_id, int)
    assert row_id >= 1


def test_insert_agent_signal_foreign_key_stored(tmp_db):
    call_id = _insert_agent_call_helper(tmp_db)

    signal_id = insert_agent_signal(
        agent="news",
        ticker="AAPL",
        trade_date="2024-03-15",
        signal=1,
        confidence=0.85,
        summary="Bullish news sentiment",
        key_fact="Vision Pro expansion",
        reasoning="Multiple positive catalysts",
        prompt_version="news_analyst_v1",
        agent_call_id=call_id,
        db_path=tmp_db,
    )

    rows = _query(tmp_db, "SELECT * FROM agent_signals WHERE id = ?", (signal_id,))
    assert len(rows) == 1
    assert rows[0]["agent_call_id"] == call_id


def test_open_and_close_trade_pnl_calculation(tmp_db):
    call_id = _insert_agent_call_helper(tmp_db)
    decision_id = _insert_trader_decision_helper(tmp_db, call_id)

    trade_id = open_trade(
        ticker="AAPL",
        direction="BUY",
        entry_price=100.0,
        shares=10,
        hold_days_target=5,
        stop_price=96.0,
        trader_decision_id=decision_id,
        alpaca_order_id="test-order-001",
        db_path=tmp_db,
    )

    close_trade(trade_id, exit_price=104.0, exit_reason="target_hit", db_path=tmp_db)

    rows = _query(tmp_db, "SELECT * FROM trades WHERE id = ?", (trade_id,))
    assert len(rows) == 1
    assert rows[0]["pnl_pct"] == pytest.approx(0.04, abs=0.001)
    assert rows[0]["pnl_usd"] == pytest.approx(40.0, abs=0.01)


def test_close_trade_removes_from_positions(tmp_db):
    call_id = _insert_agent_call_helper(tmp_db)
    decision_id = _insert_trader_decision_helper(tmp_db, call_id)

    trade_id = open_trade(
        ticker="AAPL",
        direction="BUY",
        entry_price=170.0,
        shares=5,
        hold_days_target=5,
        stop_price=163.0,
        trader_decision_id=decision_id,
        alpaca_order_id="test-order-002",
        db_path=tmp_db,
    )

    close_trade(trade_id, exit_price=175.0, exit_reason="target_hit", db_path=tmp_db)

    positions = get_open_positions(db_path=tmp_db)
    tickers_in_positions = [p["ticker"] for p in positions]
    assert "AAPL" not in tickers_in_positions


def test_get_trade_history_respects_limit(tmp_db):
    call_id = _insert_agent_call_helper(tmp_db)
    decision_id = _insert_trader_decision_helper(tmp_db, call_id)

    tickers = ["AAPL", "MSFT", "GOOGL", "NVDA", "META"]
    for ticker in tickers:
        open_trade(
            ticker=ticker,
            direction="BUY",
            entry_price=150.0,
            shares=1,
            hold_days_target=5,
            stop_price=144.0,
            trader_decision_id=decision_id,
            alpaca_order_id=f"order-{ticker}",
            db_path=tmp_db,
        )

    history = get_trade_history(limit=3, db_path=tmp_db)
    assert len(history) == 3


def test_insert_portfolio_snapshot_stores_correctly(tmp_db):
    insert_portfolio_snapshot(
        total_value=10000,
        cash=7000,
        invested=3000,
        drawdown_pct=-0.02,
        open_positions=2,
        db_path=tmp_db,
    )

    rows = _query(tmp_db, "SELECT * FROM portfolio_snapshots ORDER BY id DESC LIMIT 1")
    assert len(rows) == 1
    row = rows[0]
    assert row["total_value_usd"] == pytest.approx(10000)
    assert row["cash_usd"] == pytest.approx(7000)
    assert row["invested_usd"] == pytest.approx(3000)
    assert row["drawdown_pct"] == pytest.approx(-0.02)
    assert row["open_positions"] == 2


def test_estimate_cost_haiku_greater_than_zero():
    cost = estimate_cost("claude-haiku-4-5-20251001", 1000, 500)
    assert isinstance(cost, float)
    assert cost > 0


def test_estimate_cost_sonnet_greater_than_haiku():
    haiku_cost = estimate_cost("claude-haiku-4-5-20251001", 1000, 500)
    sonnet_cost = estimate_cost("claude-sonnet-4-6", 1000, 500)
    assert sonnet_cost > haiku_cost


def test_no_exception_on_none_optional_fields(tmp_db):
    row_id = insert_agent_call(
        agent="test_agent",
        model="claude-haiku-4-5-20251001",
        prompt_version="test_v1",
        ticker="AAPL",
        trade_date="2024-03-15",
        input_tokens=100,
        output_tokens=50,
        latency_ms=None,
        cost_usd=None,
        raw_prompt=None,
        raw_response=None,
        parsed_output=None,
        db_path=tmp_db,
    )
    assert isinstance(row_id, int)


# ---------------------------------------------------------------------------
# Pending trades tests
# ---------------------------------------------------------------------------

_FUTURE = "2099-12-31T23:59:59+00:00"
_PAST = "2020-01-01T00:00:00+00:00"


def _insert_pending_helper(db_path: Path, *, expires_at: str = _FUTURE) -> int:
    return insert_pending_trade(
        ticker="AAPL",
        direction="BUY",
        suggested_shares=10,
        suggested_price=175.0,
        conviction=8,
        confidence=0.85,
        primary_reason="Strong momentum",
        hold_days=5,
        trader_decision_id=None,
        expires_at=expires_at,
        db_path=db_path,
    )


def test_insert_pending_trade_returns_id(tmp_db):
    row_id = _insert_pending_helper(tmp_db)
    assert isinstance(row_id, int)
    assert row_id >= 1


def test_get_pending_trades_excludes_expired(tmp_db):
    _insert_pending_helper(tmp_db, expires_at=_FUTURE)
    _insert_pending_helper(tmp_db, expires_at=_PAST)
    trades = get_pending_trades(db_path=tmp_db)
    assert len(trades) == 1


def test_approve_pending_trade_changes_status(tmp_db):
    trade_id = _insert_pending_helper(tmp_db)
    result = approve_pending_trade(trade_id, db_path=tmp_db)
    assert result is True
    rows = _query(tmp_db, "SELECT * FROM pending_trades WHERE id = ?", (trade_id,))
    assert rows[0]["status"] == "approved"
    assert rows[0]["approved_ts"] is not None


def test_reject_pending_trade_stores_reason(tmp_db):
    trade_id = _insert_pending_helper(tmp_db)
    result = reject_pending_trade(trade_id, "price moved", db_path=tmp_db)
    assert result is True
    rows = _query(tmp_db, "SELECT * FROM pending_trades WHERE id = ?", (trade_id,))
    assert rows[0]["status"] == "rejected"
    assert rows[0]["rejection_reason"] == "price moved"


def test_expire_stale_pending_trades_returns_count(tmp_db):
    _insert_pending_helper(tmp_db, expires_at=_PAST)
    _insert_pending_helper(tmp_db, expires_at=_PAST)
    _insert_pending_helper(tmp_db, expires_at=_PAST)
    count = expire_stale_pending_trades(db_path=tmp_db)
    assert count == 3
    trades = get_pending_trades(db_path=tmp_db)
    assert len(trades) == 0


# ---------------------------------------------------------------------------
# Dashboard query function tests
# ---------------------------------------------------------------------------


def test_get_today_signals_returns_matching_date(tmp_db):
    call_id = _insert_agent_call_helper(tmp_db)

    for agent in ("news", "technical"):
        insert_agent_signal(
            agent=agent, ticker="AAPL", trade_date="2024-03-15",
            signal=1, confidence=0.8, summary="s", key_fact="k",
            reasoning="r", prompt_version="v1", agent_call_id=call_id,
            db_path=tmp_db,
        )

    insert_agent_signal(
        agent="news", ticker="MSFT", trade_date="2024-03-14",
        signal=-1, confidence=0.6, summary="s", key_fact="k",
        reasoning="r", prompt_version="v1", agent_call_id=call_id,
        db_path=tmp_db,
    )

    rows_15 = get_today_signals("2024-03-15", db_path=tmp_db)
    assert len(rows_15) == 2
    assert all(r["trade_date"] == "2024-03-15" for r in rows_15)

    rows_14 = get_today_signals("2024-03-14", db_path=tmp_db)
    assert len(rows_14) == 1
    assert rows_14[0]["ticker"] == "MSFT"


def test_get_ticker_detail_returns_all_sections(tmp_db):
    call_id = _insert_agent_call_helper(tmp_db)

    insert_agent_signal(
        agent="news", ticker="AAPL", trade_date="2024-03-15",
        signal=1, confidence=0.85, summary="Bullish", key_fact="kf",
        reasoning="r", prompt_version="v1", agent_call_id=call_id,
        db_path=tmp_db,
    )

    insert_researcher_output(
        side="bull", ticker="AAPL", trade_date="2024-03-15",
        conviction=8, thesis="Strong growth", reasoning="r",
        key_catalyst="iPhone", rebuttal="Valuation", suggested_hold_days=5,
        prompt_version="v1", agent_call_id=call_id, db_path=tmp_db,
    )

    insert_trader_decision(
        ticker="AAPL", trade_date="2024-03-15", decision="BUY",
        confidence=0.8, primary_reason="Momentum", hold_days=5,
        reasoning="r", market_regime="BULL", bull_conviction=8,
        bear_conviction=3, prompt_version="v1", agent_call_id=call_id,
        db_path=tmp_db,
    )

    detail = get_ticker_detail("AAPL", "2024-03-15", db_path=tmp_db)
    assert len(detail["signals"]) == 1
    assert detail["signals"][0]["agent"] == "news"
    assert len(detail["researchers"]) == 1
    assert detail["researchers"][0]["side"] == "bull"
    assert detail["decision"] is not None
    assert detail["decision"]["decision"] == "BUY"

    empty = get_ticker_detail("ZZZZ", "2024-03-15", db_path=tmp_db)
    assert empty["signals"] == []
    assert empty["researchers"] == []
    assert empty["decision"] is None


def test_get_cost_summary_counts_today(tmp_db):
    _insert_agent_call_helper(tmp_db)
    _insert_agent_call_helper(tmp_db)

    summary = get_cost_summary(db_path=tmp_db)
    assert summary["calls_today"] >= 2
    assert summary["today_usd"] > 0
    assert summary["total_usd"] > 0
    assert summary["week_usd"] >= summary["today_usd"]


def test_get_latest_health_check_returns_most_recent(tmp_db):
    assert get_latest_health_check(db_path=tmp_db) is None

    insert_health_check(
        claude_ok=1, alpaca_ok=1, yfinance_ok=1,
        data_fresh=1, kill_switch_on=0, notes="first",
        db_path=tmp_db,
    )
    insert_health_check(
        claude_ok=1, alpaca_ok=0, yfinance_ok=1,
        data_fresh=1, kill_switch_on=1, notes="second",
        db_path=tmp_db,
    )

    latest = get_latest_health_check(db_path=tmp_db)
    assert latest is not None
    assert latest["notes"] == "second"
    assert latest["kill_switch_on"] == 1
    assert latest["alpaca_api_ok"] == 0


# ---------------------------------------------------------------------------
# Parse-failed flag tests
# ---------------------------------------------------------------------------


def test_insert_agent_call_stores_parse_failed_true(tmp_db):
    """parse_failed=True should store 1 in the DB row."""
    row_id = insert_agent_call(
        agent="test_agent", model="gemini-2.5-flash", prompt_version="v1",
        ticker="AAPL", trade_date="2024-03-15",
        input_tokens=100, output_tokens=50, latency_ms=500, cost_usd=0.001,
        raw_prompt="p", raw_response="r", parsed_output="{}",
        parse_failed=True, db_path=tmp_db,
    )
    rows = _query(tmp_db, "SELECT parse_failed FROM agent_calls WHERE id = ?", (row_id,))
    assert len(rows) == 1
    assert rows[0]["parse_failed"] == 1


def test_insert_agent_call_stores_parse_failed_false(tmp_db):
    """Default parse_failed=False should store 0."""
    row_id = _insert_agent_call_helper(tmp_db)
    rows = _query(tmp_db, "SELECT parse_failed FROM agent_calls WHERE id = ?", (row_id,))
    assert len(rows) == 1
    assert rows[0]["parse_failed"] == 0


def test_get_parse_failure_rate_zero_failures(tmp_db):
    """All successful parses → 0% failure rate, is_reliable=True."""
    for _ in range(5):
        _insert_agent_call_helper(tmp_db)
    rate = get_parse_failure_rate(db_path=tmp_db)
    assert rate["total_calls"] == 5
    assert rate["failed_calls"] == 0
    assert rate["failure_rate_pct"] == 0.0
    assert rate["is_reliable"] is True


def test_get_parse_failure_rate_below_threshold(tmp_db):
    """1/100 failures → 1.0% < 2.0% threshold → is_reliable=True."""
    for _ in range(99):
        _insert_agent_call_helper(tmp_db)
    insert_agent_call(
        agent="test_agent", model="gemini-2.5-flash", prompt_version="v1",
        ticker="AAPL", trade_date="2024-03-15",
        input_tokens=100, output_tokens=50, latency_ms=500, cost_usd=0.001,
        raw_prompt="p", raw_response="r", parsed_output="{}",
        parse_failed=True, db_path=tmp_db,
    )
    rate = get_parse_failure_rate(db_path=tmp_db)
    assert rate["total_calls"] == 100
    assert rate["failed_calls"] == 1
    assert rate["failure_rate_pct"] == 1.0
    assert rate["is_reliable"] is True


def test_get_parse_failure_rate_above_threshold(tmp_db):
    """3/100 failures → 3.0% >= 2.0% threshold → is_reliable=False."""
    for _ in range(97):
        _insert_agent_call_helper(tmp_db)
    for _ in range(3):
        insert_agent_call(
            agent="test_agent", model="gemini-2.5-flash", prompt_version="v1",
            ticker="AAPL", trade_date="2024-03-15",
            input_tokens=100, output_tokens=50, latency_ms=500, cost_usd=0.001,
            raw_prompt="p", raw_response="r", parsed_output="{}",
            parse_failed=True, db_path=tmp_db,
        )
    rate = get_parse_failure_rate(db_path=tmp_db)
    assert rate["total_calls"] == 100
    assert rate["failed_calls"] == 3
    assert rate["failure_rate_pct"] == 3.0
    assert rate["is_reliable"] is False


# ---------------------------------------------------------------------------
# get_latest_snapshot — fresh deploy scenario
# ---------------------------------------------------------------------------


def test_get_latest_snapshot_empty_table(tmp_db):
    """Fresh deploy: no snapshots → returns None."""
    result = get_latest_snapshot(db_path=tmp_db)
    assert result is None


def test_get_latest_snapshot_returns_most_recent(tmp_db):
    """Multiple snapshots → returns the latest one (highest id)."""
    insert_portfolio_snapshot(
        total_value=9000.0, cash=7000.0, invested=2000.0,
        drawdown_pct=2.0, open_positions=1,
        unrealized_pnl=-100.0, db_path=tmp_db,
    )
    insert_portfolio_snapshot(
        total_value=11000.0, cash=6000.0, invested=5000.0,
        drawdown_pct=0.3, open_positions=4,
        unrealized_pnl=500.0, db_path=tmp_db,
    )
    snap = get_latest_snapshot(db_path=tmp_db)
    assert snap is not None
    assert snap["total_value_usd"] == 11000.0
    assert snap["cash_usd"] == 6000.0
    assert snap["unrealized_pnl"] == 500.0
    assert snap["open_positions"] == 4


def test_insert_blocked_signal_persists_row(tmp_db):
    """insert_blocked_signal must write all fields and return a positive row id."""
    row_id = insert_blocked_signal(
        trade_date="2024-03-15",
        ticker="AVGO",
        direction="SELL",
        conviction=7.0,
        block_reason="long_only",
        trader_summary="Strong bearish momentum",
        bull_conviction=4.0,
        bear_conviction=8.0,
        db_path=tmp_db,
    )
    assert row_id > 0

    rows = _query(tmp_db, "SELECT * FROM blocked_signals WHERE id = ?", (row_id,))
    assert len(rows) == 1
    row = rows[0]
    assert row["ticker"] == "AVGO"
    assert row["direction"] == "SELL"
    assert row["conviction"] == 7.0
    assert row["block_reason"] == "long_only"
    assert row["trader_summary"] == "Strong bearish momentum"
    assert row["bull_conviction"] == 4.0
    assert row["bear_conviction"] == 8.0
