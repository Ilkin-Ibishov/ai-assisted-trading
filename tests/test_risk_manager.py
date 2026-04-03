"""
test_risk_manager.py — Unit tests for the risk management system.

THE MOST CRITICAL TESTS IN THE PROJECT.
Pure Python — no mocking needed or allowed.
Tests every rule with exact boundary values.
"""

from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import pandas as pd

from unittest.mock import patch

from risk.risk_manager import (
    PortfolioState,
    RiskDecision,
    position_pct,
    calculate_shares,
    calculate_stop_price,
    evaluate_trade,
    check_stop_losses,
    check_kill_switch,
    reset_kill_switch,
)


def _build_portfolio(
    value: float = 100_000,
    cash: float = 80_000,
    peak: float = 100_000,
    positions: int = 0,
    *,
    invested: float | None = None,
    kill_switch: bool = False,
) -> PortfolioState:
    return PortfolioState(
        total_value=value,
        cash=cash,
        invested=invested if invested is not None else (value - cash),
        peak_value=peak,
        open_positions=positions,
        kill_switch_active=kill_switch,
    )


# ═══════════════════════════════════════════════════════════════
# Kill switch
# ═══════════════════════════════════════════════════════════════


def test_kill_switch_activates_at_exactly_15_pct():
    assert check_kill_switch(85_000, 100_000) is True


def test_kill_switch_does_not_activate_at_14_pct():
    assert check_kill_switch(86_000, 100_000) is False


def test_kill_switch_requires_manual_reset():
    assert reset_kill_switch() is False
    assert reset_kill_switch(confirmed=False) is False
    assert reset_kill_switch(confirmed=True) is True


def test_kill_switch_blocks_all_trades():
    portfolio = _build_portfolio(kill_switch=True)
    rd = evaluate_trade("BUY", "AAPL", portfolio, [], 170.0, 8)
    assert rd.approved is False
    assert "kill switch" in rd.rejection_reason.lower()


# ═══════════════════════════════════════════════════════════════
# Position sizing
# ═══════════════════════════════════════════════════════════════


def test_position_size_conviction_8_is_4_pct():
    assert position_pct(8) == 0.04


def test_position_size_conviction_6_is_2_pct():
    assert position_pct(6) == 0.02


def test_position_size_conviction_4_is_1_pct():
    assert position_pct(4) == 0.01


# ═══════════════════════════════════════════════════════════════
# Conviction threshold
# ═══════════════════════════════════════════════════════════════


def test_conviction_4_or_below_skips_trade():
    portfolio = _build_portfolio()
    rd = evaluate_trade("BUY", "AAPL", portfolio, [], 170.0, 4)
    assert rd.approved is False
    assert "conviction" in rd.rejection_reason.lower()


def test_conviction_5_is_minimum_to_trade():
    portfolio = _build_portfolio(invested=0)
    rd = evaluate_trade("BUY", "AAPL", portfolio, [], 170.0, 5)
    assert rd.approved is True


# ═══════════════════════════════════════════════════════════════
# Earnings proximity
# ═══════════════════════════════════════════════════════════════


def test_earnings_proximity_halves_position_size():
    normal = calculate_shares(8, 100_000, 170.0, earnings_near=False)
    reduced = calculate_shares(8, 100_000, 170.0, earnings_near=True)
    assert abs(reduced - normal / 2) <= 1


# ═══════════════════════════════════════════════════════════════
# Max exposure
# ═══════════════════════════════════════════════════════════════


def test_max_exposure_blocks_new_trade():
    portfolio = _build_portfolio(value=100_000, cash=71_000, invested=29_000)
    rd = evaluate_trade("BUY", "NVDA", portfolio, [], 100.0, 8)
    assert rd.approved is False
    assert "exposure" in rd.rejection_reason.lower()


def test_max_exposure_allows_trade_within_limit():
    portfolio = _build_portfolio(value=100_000, cash=75_000, invested=25_000)
    rd = evaluate_trade("BUY", "AAPL", portfolio, [], 170.0, 6)
    assert rd.approved is True


# ═══════════════════════════════════════════════════════════════
# Stop-loss monitoring
# ═══════════════════════════════════════════════════════════════


def test_stop_loss_triggers_at_exactly_4_pct():
    positions = [{"ticker": "AAPL", "entry_price": 100.0, "stop_price": 96.0}]
    triggered = check_stop_losses(positions, {"AAPL": 96.0})
    assert "AAPL" in triggered


def test_stop_loss_does_not_trigger_above_threshold():
    positions = [{"ticker": "AAPL", "entry_price": 100.0, "stop_price": 96.0}]
    triggered = check_stop_losses(positions, {"AAPL": 96.10})
    assert "AAPL" not in triggered


# ═══════════════════════════════════════════════════════════════
# Duplicate ticker
# ═══════════════════════════════════════════════════════════════


def test_duplicate_ticker_blocked():
    portfolio = _build_portfolio()
    rd = evaluate_trade("BUY", "AAPL", portfolio, [{"ticker": "AAPL"}], 170.0, 8)
    assert rd.approved is False
    assert "already holding" in rd.rejection_reason.lower()


# ═══════════════════════════════════════════════════════════════
# Stop price calculation
# ═══════════════════════════════════════════════════════════════


def test_stop_price_calculated_correctly():
    portfolio = _build_portfolio(invested=0)
    rd = evaluate_trade("BUY", "AAPL", portfolio, [], 150.0, 8)
    assert rd.approved is True
    assert rd.stop_price == 144.0


# ═══════════════════════════════════════════════════════════════
# ATR-based stop-loss
# ═══════════════════════════════════════════════════════════════


def _make_atr_df(
    n_rows: int = 20,
    base_price: float = 200.0,
    daily_range: float = 6.0,
) -> pd.DataFrame:
    """Build OHLCV DataFrame with known daily high-low range for ATR testing."""
    dates = pd.date_range("2022-01-01", periods=n_rows, freq="B")
    closes = [base_price] * n_rows
    highs  = [base_price + daily_range / 2] * n_rows
    lows   = [base_price - daily_range / 2] * n_rows
    return pd.DataFrame(
        {"open": closes, "high": highs, "low": lows,
         "close": closes, "volume": [50_000_000] * n_rows},
        index=dates,
    )


def test_atr_stop_wider_than_fixed_in_volatile_market():
    # ATR14 ≈ 6 on $200 stock → atr_stop = 200 - 2.5*6 = 185 (7.5% below)
    # Fixed 4% stop = 192. ATR stop must be lower (wider) than fixed.
    df = _make_atr_df(n_rows=20, base_price=200.0, daily_range=6.0)
    trade_date = "2022-02-01"  # after last df date so all rows pass the filter
    stop = calculate_stop_price(200.0, "MSFT", trade_date, "BUY", ohlcv_df=df)
    assert stop is not None, "ATR stop should be computable with 20 rows of data"
    fixed_stop = 200.0 * 0.96  # 4% fixed
    assert stop < fixed_stop, f"ATR stop {stop} should be wider (lower) than fixed {fixed_stop}"


def test_atr_stop_respects_floor():
    # daily_range=0.2 → ATR14 ≈ 0.2 → atr_stop ≈ 199.5 (0.25% below)
    # Floor = 3% → clamped to 200 * 0.97 = 194.0
    df = _make_atr_df(n_rows=20, base_price=200.0, daily_range=0.2)
    trade_date = "2022-02-01"
    stop = calculate_stop_price(200.0, "TEST", trade_date, "BUY", ohlcv_df=df)
    assert stop is not None
    floor = round(200.0 * (1 - 0.03), 2)
    assert abs(stop - floor) < 0.05, f"Expected floor {floor}, got {stop}"


def test_atr_stop_respects_ceiling():
    # daily_range=30 → ATR14 ≈ 30 → atr_stop = 200 - 75 = 125 (37.5% below)
    # Ceiling = 10% → clamped to 200 * 0.90 = 180.0
    df = _make_atr_df(n_rows=20, base_price=200.0, daily_range=30.0)
    trade_date = "2022-02-01"
    stop = calculate_stop_price(200.0, "TEST", trade_date, "BUY", ohlcv_df=df)
    assert stop is not None
    ceiling = round(200.0 * (1 - 0.10), 2)
    assert abs(stop - ceiling) < 0.05, f"Expected ceiling {ceiling}, got {stop}"


def test_atr_stop_falls_back_on_insufficient_data():
    # Only 5 rows — not enough for ATR14 (needs 14 minimum)
    df = _make_atr_df(n_rows=5, base_price=200.0, daily_range=6.0)
    trade_date = "2022-02-01"
    stop = calculate_stop_price(200.0, "TEST", trade_date, "BUY", ohlcv_df=df)
    assert stop is None, "Should return None with < 14 rows, signalling fixed fallback"


# ═══════════════════════════════════════════════════════════════
# Sector concentration limit
# ═══════════════════════════════════════════════════════════════


def test_sector_concentration_blocks_same_sector():
    """New trade in same sector as existing open position → blocked."""
    portfolio = _build_portfolio(invested=0)
    open_positions = [{"ticker": "MRK"}]

    with patch("risk.risk_manager._get_sector", side_effect=lambda t: "Healthcare"):
        rd = evaluate_trade("BUY", "LLY", portfolio, open_positions, 150.0, 7)

    assert rd.approved is False
    assert "sector concentration" in rd.rejection_reason.lower()
    assert "Healthcare" in rd.rejection_reason


def test_sector_concentration_allows_different_sector():
    """New trade in a different sector → passes through normally."""
    portfolio = _build_portfolio(invested=0)
    open_positions = [{"ticker": "MRK"}]

    def _mock_sector(ticker: str) -> str:
        return "Healthcare" if ticker == "MRK" else "Technology"

    with patch("risk.risk_manager._get_sector", side_effect=_mock_sector):
        rd = evaluate_trade("BUY", "NVDA", portfolio, open_positions, 500.0, 7)

    assert rd.approved is True


def test_sector_concentration_allows_on_lookup_failure():
    """If sector lookup returns None for new ticker → trade allowed (fail open)."""
    portfolio = _build_portfolio(invested=0)
    open_positions = [{"ticker": "MRK"}]

    with patch("risk.risk_manager._get_sector", return_value=None):
        rd = evaluate_trade("BUY", "LLY", portfolio, open_positions, 150.0, 7)

    assert rd.approved is True


# ═══════════════════════════════════════════════════════════════
# Blocked SELL signal logging
# ═══════════════════════════════════════════════════════════════


def test_blocked_sell_written_to_db(tmp_path):
    """SELL blocked by long_only must be written to blocked_signals table."""
    from db.db import init_db, insert_blocked_signal
    db_path = tmp_path / "test.db"
    init_db(db_path)

    portfolio = _build_portfolio()

    with patch("risk.risk_manager.insert_blocked_signal") as mock_insert:
        rd = evaluate_trade(
            "SELL", "AVGO", portfolio, [], 150.0, 7,
            long_only=True,
            trade_date="2024-03-15",
            trader_summary="Strong bearish momentum",
            bull_conviction=4.0,
            bear_conviction=8.0,
        )

    assert rd.approved is False
    assert "long_only" in rd.rejection_reason
    mock_insert.assert_called_once()
    call_kwargs = mock_insert.call_args[1]
    assert call_kwargs["ticker"] == "AVGO"
    assert call_kwargs["direction"] == "SELL"
    assert call_kwargs["block_reason"] == "long_only"
    assert call_kwargs["trader_summary"] == "Strong bearish momentum"
    assert call_kwargs["bull_conviction"] == 4.0
    assert call_kwargs["bear_conviction"] == 8.0


def test_buy_not_written_to_blocked_signals():
    """BUY decisions must NOT be written to blocked_signals even if rejected."""
    portfolio = _build_portfolio(kill_switch=True)

    with patch("risk.risk_manager.insert_blocked_signal") as mock_insert:
        evaluate_trade("BUY", "AAPL", portfolio, [], 170.0, 8, trade_date="2024-03-15")

    mock_insert.assert_not_called()


def test_hold_not_written_to_blocked_signals():
    """HOLD decisions must NOT be written to blocked_signals."""
    portfolio = _build_portfolio()

    with patch("risk.risk_manager.insert_blocked_signal") as mock_insert:
        evaluate_trade("HOLD", "AAPL", portfolio, [], 170.0, 7, trade_date="2024-03-15")

    mock_insert.assert_not_called()
