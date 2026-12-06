"""
test_vetoes.py — Hard veto layer (risk/vetoes.py) and its orchestrator wiring.

Pure Python boundary tests, plus integration through process_single_ticker.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from risk.vetoes import check_vetoes, compute_atr
from tests.test_orchestrator import (
    _MockAnalyst,
    _make_mock_agents,
    _make_portfolio,
    _make_snapshot,
    _patch_externals,
    _stop_patches,
)
from pipeline.orchestrator import process_single_ticker

_CFG = {
    "enabled": True,
    "analyst_dissent_min_confidence": 0.75,
    "block_counter_regime": True,
    "chase_max_atr_move": 2.0,
}


def _analysts(news=(1, 0.7), technical=(1, 0.7), fundamentals=(0, 0.5)) -> dict:
    return {
        name: {"signal": sig, "confidence": conf, "agent": name}
        for name, (sig, conf) in
        {"news": news, "technical": technical, "fundamentals": fundamentals}.items()
    }


def _bars(n: int = 20, last_move: float = 0.0, rng: float = 2.0) -> list[dict]:
    """Flat bars at 100 with high-low range *rng* (TR = rng), last bar moved by *last_move*."""
    rows = [{"high": 100 + rng / 2, "low": 100 - rng / 2, "close": 100.0} for _ in range(n - 1)]
    c = 100.0 + last_move
    rows.append({"high": max(c, 100) + rng / 2, "low": min(c, 100) - rng / 2, "close": c})
    return rows


# ── compute_atr ───────────────────────────────────────────────


def test_atr_flat_bars_equals_range():
    assert compute_atr(_bars(20)) == 2.0


def test_atr_insufficient_rows_returns_none():
    assert compute_atr(_bars(14)) is None


def test_atr_missing_fields_returns_none():
    assert compute_atr([{"close": 100.0}] * 20) is None


# ── analyst_dissent ───────────────────────────────────────────


def test_no_veto_when_analysts_agree():
    assert check_vetoes("BUY", analyst_outputs=_analysts(), regime="NEUTRAL",
                        ohlcv_rows=_bars(), cfg_vetoes=_CFG) == []


def test_dissent_at_threshold_vetoes():
    v = check_vetoes("BUY", analyst_outputs=_analysts(fundamentals=(-1, 0.75)),
                     regime="NEUTRAL", ohlcv_rows=_bars(), cfg_vetoes=_CFG)
    assert [x.code for x in v] == ["analyst_dissent"]
    assert "fundamentals" in v[0].detail


def test_dissent_below_threshold_passes():
    v = check_vetoes("BUY", analyst_outputs=_analysts(fundamentals=(-1, 0.74)),
                     regime="NEUTRAL", ohlcv_rows=_bars(), cfg_vetoes=_CFG)
    assert v == []


def test_dissent_direction_aware_for_sell():
    v = check_vetoes("SELL", analyst_outputs=_analysts(news=(1, 0.9)),
                     regime="NEUTRAL", ohlcv_rows=_bars(), cfg_vetoes=_CFG)
    assert "analyst_dissent" in [x.code for x in v]


def test_dissent_disabled_with_null():
    cfg = {**_CFG, "analyst_dissent_min_confidence": None}
    v = check_vetoes("BUY", analyst_outputs=_analysts(news=(-1, 0.99)),
                     regime="NEUTRAL", ohlcv_rows=_bars(), cfg_vetoes=cfg)
    assert v == []


# ── counter_regime ────────────────────────────────────────────


def test_buy_in_bear_vetoed():
    v = check_vetoes("BUY", analyst_outputs=_analysts(), regime="BEAR",
                     ohlcv_rows=_bars(), cfg_vetoes=_CFG)
    assert [x.code for x in v] == ["counter_regime"]


def test_buy_in_bull_and_neutral_allowed():
    for regime in ("BULL", "NEUTRAL"):
        assert check_vetoes("BUY", analyst_outputs=_analysts(), regime=regime,
                            ohlcv_rows=_bars(), cfg_vetoes=_CFG) == []


def test_sell_in_bull_vetoed():
    v = check_vetoes("SELL", analyst_outputs=_analysts((-1, .7), (-1, .7)), regime="BULL",
                     ohlcv_rows=_bars(), cfg_vetoes=_CFG)
    assert [x.code for x in v] == ["counter_regime"]


# ── chase ─────────────────────────────────────────────────────


def test_chase_vetoes_big_up_move_on_buy():
    # ATR over last 14 TRs: 13 x 2.0 + (2.0 + 6.0) on the jump bar ≈ 2.43 → 6.0 > 2 x 2.43
    v = check_vetoes("BUY", analyst_outputs=_analysts(), regime="NEUTRAL",
                     ohlcv_rows=_bars(last_move=6.0), cfg_vetoes=_CFG)
    assert [x.code for x in v] == ["chase"]


def test_chase_ignores_small_move():
    v = check_vetoes("BUY", analyst_outputs=_analysts(), regime="NEUTRAL",
                     ohlcv_rows=_bars(last_move=3.0), cfg_vetoes=_CFG)
    assert v == []


def test_chase_ignores_move_against_trade():
    # A big DOWN bar is not chasing for a BUY.
    v = check_vetoes("BUY", analyst_outputs=_analysts(), regime="NEUTRAL",
                     ohlcv_rows=_bars(last_move=-6.0), cfg_vetoes=_CFG)
    assert v == []


def test_chase_fails_open_without_data():
    for rows in (None, [], _bars(5, last_move=50.0)):
        assert check_vetoes("BUY", analyst_outputs=_analysts(), regime="NEUTRAL",
                            ohlcv_rows=rows, cfg_vetoes=_CFG) == []


# ── switches / combos ─────────────────────────────────────────


def test_master_switch_disables_all():
    v = check_vetoes("BUY", analyst_outputs=_analysts(news=(-1, 0.99)), regime="BEAR",
                     ohlcv_rows=_bars(last_move=10.0), cfg_vetoes={**_CFG, "enabled": False})
    assert v == []


def test_hold_never_vetoed():
    assert check_vetoes("HOLD", analyst_outputs=_analysts(news=(-1, 0.99)), regime="BEAR",
                        ohlcv_rows=_bars(), cfg_vetoes=_CFG) == []


def test_multiple_vetoes_all_reported():
    v = check_vetoes("BUY", analyst_outputs=_analysts(news=(-1, 0.9)), regime="BEAR",
                     ohlcv_rows=_bars(last_move=6.0), cfg_vetoes=_CFG)
    assert {x.code for x in v} == {"analyst_dissent", "counter_regime", "chase"}


# ── orchestrator wiring ───────────────────────────────────────


def test_orchestrator_veto_blocks_trade_and_logs():
    agents = _make_mock_agents()
    agents["fundamentals"] = _MockAnalyst("fundamentals", signal=-1, confidence=0.9)
    patchers, mocks = _patch_externals()
    try:
        with patch("pipeline.orchestrator.insert_blocked_signal", return_value=1) as blocked:
            result = process_single_ticker(
                "AAPL", "2024-03-15", _make_snapshot(), "NEUTRAL",
                _make_portfolio(), [], agents=agents,
            )
        assert result["status"] == "vetoed"
        assert result["risk"]["approved"] is False
        assert result["risk"]["rejection_reason"] == "veto:analyst_dissent"
        assert result["vetoes"][0]["code"] == "analyst_dissent"
        mocks["execute_auto_trade"].assert_not_called()
        blocked.assert_called_once()
        assert blocked.call_args.kwargs["block_reason"] == "veto:analyst_dissent"
        assert blocked.call_args.kwargs["db_path"] is None
    finally:
        _stop_patches(patchers)


def test_orchestrator_counter_regime_veto():
    agents = _make_mock_agents()
    patchers, mocks = _patch_externals()
    try:
        with patch("pipeline.orchestrator.insert_blocked_signal", return_value=1):
            result = process_single_ticker(
                "AAPL", "2024-03-15", _make_snapshot(), "BEAR",
                _make_portfolio(), [], agents=agents,
            )
        assert result["risk"]["rejection_reason"] == "veto:counter_regime"
        mocks["execute_auto_trade"].assert_not_called()
    finally:
        _stop_patches(patchers)


def test_orchestrator_long_only_sell_not_vetoed_but_blocked_by_risk():
    """long_only SELLs keep their existing 'long_only' block reason, not a veto."""
    agents = _make_mock_agents(decision="SELL")
    patchers, _ = _patch_externals()
    try:
        with patch("pipeline.orchestrator.insert_blocked_signal") as blocked:
            result = process_single_ticker(
                "AAPL", "2024-03-15", _make_snapshot(), "BULL",
                _make_portfolio(), [], agents=agents, long_only=True,
            )
        assert "vetoes" not in result
        assert "long_only" in result["risk"]["rejection_reason"]
        blocked.assert_not_called()
    finally:
        _stop_patches(patchers)


def test_orchestrator_clean_trade_still_executes():
    agents = _make_mock_agents()
    patchers, mocks = _patch_externals()
    try:
        result = process_single_ticker(
            "AAPL", "2024-03-15", _make_snapshot(), "NEUTRAL",
            _make_portfolio(), [], agents=agents,
        )
        assert "vetoes" not in result
        assert result["risk"]["approved"] is True
        mocks["execute_auto_trade"].assert_called_once()
    finally:
        _stop_patches(patchers)
