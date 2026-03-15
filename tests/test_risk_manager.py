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

from risk.risk_manager import (
    PortfolioState,
    RiskDecision,
    position_pct,
    calculate_shares,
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
