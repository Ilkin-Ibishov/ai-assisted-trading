from __future__ import annotations

import pandas as pd

from evaluation.baseline_eval import (
    _compute_forward_return,
    _ground_truth_label,
    _map_signal_to_decision,
    _build_confusion_and_metrics,
    _compute_strategy_returns,
)


def test_map_signal_to_decision():
    assert _map_signal_to_decision(1) == "BUY"
    assert _map_signal_to_decision(-1) == "SELL"
    assert _map_signal_to_decision(0) == "HOLD"


def test_ground_truth_label():
    assert _ground_truth_label(0.01) == 1
    assert _ground_truth_label(-0.01) == -1
    assert _ground_truth_label(0.0) == 0


def test_compute_forward_return_uses_5_business_days():
    # Create 10 business days of ascending closes
    idx = pd.bdate_range("2024-01-01", periods=10)
    df = pd.DataFrame({"close": [100 + i for i in range(10)]}, index=idx)

    # trade_date two days after the 5th bar; function will anchor to last bar < trade_date
    trade_date = (idx[4] + pd.Timedelta(days=2)).strftime("%Y-%m-%d")

    fwd = _compute_forward_return(df, trade_date, horizon_days=5)
    # entry at idx[4] -> close = 104, forward at idx[9] -> close = 109
    expected = (109 - 104) / 104
    assert fwd is not None
    assert abs(fwd - expected) < 1e-9


def test_build_confusion_and_metrics_basic():
    decisions = ["BUY", "BUY", "SELL", "HOLD", "HOLD"]
    gts = [1, -1, -1, 1, -1]
    m = _build_confusion_and_metrics(decisions, gts)

    assert m["samples"] == 5
    # HOLD is always correct; first BUY correct, second BUY incorrect, SELL correct
    # correct = 1 (BUY) + 1 (SELL) + 2 (HOLD) = 4
    assert abs(m["accuracy"] - 0.8) < 1e-9


def test_compute_strategy_returns_buy_sell_hold_mapping():
    decisions = ["BUY", "SELL", "HOLD"]
    forward = [0.10, 0.05, 0.20]
    r = _compute_strategy_returns(decisions, forward)
    # BUY -> +0.10, SELL -> -0.05, HOLD -> 0.0
    assert r["samples"] == 3
    expected_mean = (0.10 - 0.05 + 0.0) / 3
    assert abs(r["avg_return"] - expected_mean) < 1e-6

