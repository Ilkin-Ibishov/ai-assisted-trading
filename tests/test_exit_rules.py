"""
test_exit_rules.py — Shared exit rules (risk/exit_rules.py), backtest wiring,
live exit monitor and the DB helpers they use.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backtest.backtester import BacktestPosition, _check_exits
from db.db import get_open_positions, get_trade, open_trade, update_position_stop
from execution.base_broker import OrderResult
from risk.exit_rules import evaluate_exit
from risk.risk_manager import PortfolioState
import scheduler.scheduler as sched

_CFG = {"breakeven_trigger_r": 1.0, "time_stop_days": 3, "time_stop_max_return": 0.0}


def _ev(**kw):
    base = dict(direction="BUY", entry_price=100.0, stop_price=95.0, price=100.0,
                days_held=1, hold_days_target=10, cfg_exits=_CFG)
    base.update(kw)
    return evaluate_exit(**base)


# ── pure rules ────────────────────────────────────────────────


def test_nothing_happens_in_normal_range():
    d = _ev(price=101.0)
    assert d.exit_reason is None and d.new_stop is None


def test_stop_loss_at_stop_exactly():
    assert _ev(price=95.0).exit_reason == "stop_loss"


def test_stop_beats_everything_else():
    assert _ev(price=94.0, days_held=20).exit_reason == "stop_loss"


def test_breakeven_ratchet_at_1r():
    d = _ev(price=105.0)  # gain 5 == risk 5
    assert d.exit_reason is None and d.new_stop == 100.0


def test_no_ratchet_below_1r():
    assert _ev(price=104.99).new_stop is None


def test_no_ratchet_once_stop_at_entry():
    assert _ev(stop_price=100.0, price=110.0).new_stop is None


def test_breakeven_stop_labelled():
    assert _ev(stop_price=100.0, price=99.9).exit_reason == "breakeven_stop"


def test_hold_days_target():
    assert _ev(price=102.0, days_held=10, hold_days_target=10).exit_reason == "hold_days"


def test_time_stop_when_flat_after_n_days():
    assert _ev(price=100.0, days_held=3).exit_reason == "time_stop"
    assert _ev(price=99.0, days_held=4).exit_reason == "time_stop"


def test_no_time_stop_when_working():
    assert _ev(price=100.5, days_held=3).exit_reason is None


def test_no_time_stop_before_n_days():
    assert _ev(price=99.0, days_held=2).exit_reason is None


def test_time_exits_suppressed_intraday():
    assert _ev(price=99.0, days_held=5, time_exits_allowed=False).exit_reason is None
    assert _ev(price=102.0, days_held=10, hold_days_target=10,
               time_exits_allowed=False).exit_reason is None
    # stops still fire
    assert _ev(price=90.0, time_exits_allowed=False).exit_reason == "stop_loss"


def test_rules_disabled_with_null():
    cfg = {"breakeven_trigger_r": None, "time_stop_days": None, "time_stop_max_return": None}
    d = _ev(price=110.0, days_held=5, cfg_exits=cfg)
    assert d.exit_reason is None and d.new_stop is None


def test_short_side_mirrors_long():
    s = dict(direction="SELL", entry_price=100.0, stop_price=105.0)
    assert _ev(**s, price=105.0).exit_reason == "stop_loss"
    assert _ev(**s, price=95.0).new_stop == 100.0
    assert _ev(**s, price=100.0, days_held=3).exit_reason == "time_stop"
    assert _ev(direction="SELL", entry_price=100.0, stop_price=100.0,
               price=100.1).exit_reason == "breakeven_stop"


def test_missing_stop_skips_stop_and_ratchet():
    d = _ev(stop_price=None, price=50.0)
    assert d.exit_reason is None and d.new_stop is None


# ── backtester wiring ─────────────────────────────────────────


def _portfolio():
    return PortfolioState(total_value=100_000, cash=90_000, invested=10_000,
                          peak_value=100_000, open_positions=1, kill_switch_active=False)


def _pos(days_held=0, stop=95.0):
    return BacktestPosition(ticker="AAPL", direction="BUY", entry_price=100.0, shares=10,
                            stop_price=stop, entry_date="2024-03-01", hold_days_target=10,
                            days_held=days_held)


def test_backtest_ratchet_moves_stop_in_place():
    positions = {"AAPL": _pos()}
    with patch("backtest.backtester._get_close_price", return_value=106.0):
        _check_exits("2024-03-04", positions, _portfolio(), [], 0.0, cfg_exits=_CFG)
    assert positions["AAPL"].stop_price == 100.0


def test_backtest_time_stop_closes_with_reason():
    positions = {"AAPL": _pos(days_held=2)}
    log: list[dict] = []
    with patch("backtest.backtester._get_close_price", return_value=99.0):
        _check_exits("2024-03-06", positions, _portfolio(), log, 0.0, cfg_exits=_CFG)
    assert positions == {}
    assert log[0]["exit_reason"] == "time_stop"


def test_backtest_breakeven_then_breakeven_stop():
    positions = {"AAPL": _pos()}
    log: list[dict] = []
    with patch("backtest.backtester._get_close_price", return_value=106.0):
        _check_exits("2024-03-04", positions, _portfolio(), log, 0.0, cfg_exits=_CFG)
    with patch("backtest.backtester._get_close_price", return_value=99.5):
        _check_exits("2024-03-05", positions, _portfolio(), log, 0.0, cfg_exits=_CFG)
    assert log[0]["exit_reason"] == "breakeven_stop"


# ── DB helpers ────────────────────────────────────────────────


def test_update_position_stop_and_get_trade(tmp_db):
    tid = open_trade("AAPL", "BUY", 100.0, 10, 7, 95.0, None, "x", db_path=tmp_db)
    assert update_position_stop(tid, 100.0, db_path=tmp_db) is True
    assert get_open_positions(db_path=tmp_db)[0]["stop_price"] == 100.0
    trade = get_trade(tid, db_path=tmp_db)
    assert trade["direction"] == "BUY" and trade["hold_days_target"] == 7
    assert get_trade(99999, db_path=tmp_db) is None


# ── live exit monitor ─────────────────────────────────────────


def test_trading_days_held_counts_sessions_after_entry():
    # Entry Fri 2024-03-01 (14:00 UTC) → Mon 03-04 = 1, Wed 03-06 = 3
    assert sched._trading_days_held("2024-03-01T14:00:00+00:00", "2024-03-01") == 0
    assert sched._trading_days_held("2024-03-01T14:00:00+00:00", "2024-03-04") == 1
    assert sched._trading_days_held("2024-03-01T14:00:00+00:00", "2024-03-06") == 3
    assert sched._trading_days_held(None, "2024-03-06") == 0


def _run_monitor(now_et: datetime, price: float, pos: dict, trade: dict, exits_cfg=None):
    exits_cfg = exits_cfg or {**_CFG, "time_exit_after_et": "15:45"}
    fake_dt = MagicMock()
    fake_dt.now.return_value = now_et
    fake_dt.fromisoformat = datetime.fromisoformat
    with patch.object(sched, "datetime", fake_dt), \
         patch.object(sched, "get_open_positions", return_value=[pos]), \
         patch.object(sched, "get_current_prices", return_value={pos["ticker"]: price}), \
         patch.object(sched, "get_trade", return_value=trade), \
         patch.object(sched, "load_config", return_value={"exits": exits_cfg}), \
         patch.object(sched, "update_position_stop", return_value=True) as upd, \
         patch.object(sched, "execute_exit", return_value=OrderResult(
             success=True, order_id="o1", filled_price=price, shares=10, error=None)) as ex, \
         patch.object(sched, "close_trade") as close, \
         patch.object(sched, "send_alert"):
        sched.exit_monitor()
    return upd, ex, close


_POS = {"ticker": "AAPL", "trade_id": 7, "entry_price": 100.0, "shares": 10,
        "stop_price": 95.0, "entry_ts": "2024-03-01T14:00:00+00:00"}
_TRADE = {"id": 7, "direction": "BUY", "hold_days_target": 10}


def test_live_time_stop_waits_for_close_window():
    morning = datetime(2024, 3, 6, 11, 0, tzinfo=sched.ET)
    _, ex, close = _run_monitor(morning, 99.0, _POS, _TRADE)
    ex.assert_not_called()
    late = datetime(2024, 3, 6, 15, 50, tzinfo=sched.ET)
    _, ex, close = _run_monitor(late, 99.0, _POS, _TRADE)
    ex.assert_called_once_with("AAPL", "BUY", 10)
    assert close.call_args.kwargs["exit_reason"] == "time_stop"


def test_live_hold_days_exit_now_exists():
    late = datetime(2024, 3, 6, 15, 50, tzinfo=sched.ET)
    _, ex, close = _run_monitor(late, 102.0, _POS, {**_TRADE, "hold_days_target": 3})
    assert close.call_args.kwargs["exit_reason"] == "hold_days"


def test_live_stop_loss_any_time_and_never_reopens_trade():
    morning = datetime(2024, 3, 4, 10, 0, tzinfo=sched.ET)
    _, ex, close = _run_monitor(morning, 94.0, _POS, _TRADE)
    ex.assert_called_once_with("AAPL", "BUY", 10)
    assert close.call_args.kwargs["exit_reason"] == "stop_loss"


def test_live_breakeven_ratchet_persists_without_trading():
    morning = datetime(2024, 3, 4, 10, 0, tzinfo=sched.ET)
    upd, ex, close = _run_monitor(morning, 106.0, _POS, _TRADE)
    upd.assert_called_once_with(7, 100.0)
    ex.assert_not_called()
    close.assert_not_called()


def test_live_monitor_idle_outside_market_hours():
    night = datetime(2024, 3, 4, 20, 0, tzinfo=sched.ET)
    _, ex, _ = _run_monitor(night, 50.0, _POS, _TRADE)
    ex.assert_not_called()


def test_execute_exit_ignores_kill_switch_and_does_not_open_trade():
    from execution import executor
    broker = MagicMock()
    broker.is_market_open.return_value = True
    broker.place_market_order.return_value = OrderResult(
        success=True, order_id="o", filled_price=99.0, shares=10, error=None)
    with patch.object(executor, "get_broker", return_value=broker), \
         patch.object(executor, "_is_kill_switch_active", return_value=True), \
         patch.object(executor, "open_trade") as ot:
        r = executor.execute_exit("AAPL", "BUY", 10)
    assert r.success
    broker.place_market_order.assert_called_once_with("AAPL", 10, "sell")
    ot.assert_not_called()


def test_config_overrides_for_baseline_ab():
    from config.loader import load_config, set_config_overrides
    try:
        set_config_overrides({"vetoes": {"enabled": False}, "exits": {"time_stop_days": None}})
        cfg = load_config()
        assert cfg["vetoes"]["enabled"] is False
        assert cfg["exits"]["time_stop_days"] is None
        assert cfg["exits"]["breakeven_trigger_r"] == 1.0  # untouched keys survive
    finally:
        set_config_overrides({})
    assert load_config()["vetoes"]["enabled"] is True
