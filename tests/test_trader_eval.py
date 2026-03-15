from __future__ import annotations

from evaluation.trader_eval import _build_confusion_and_metrics


def test_build_confusion_and_metrics_trader_basic():
    decisions = ["BUY", "SELL", "HOLD", "BUY"]
    gts = [1, -1, 1, -1]
    m = _build_confusion_and_metrics(decisions, gts)

    assert m["samples"] == 4
    # HOLD always correct; first BUY correct, SELL correct, second BUY incorrect
    # correct = 1 (BUY) + 1 (SELL) + 1 (HOLD) = 3
    assert abs(m["accuracy"] - 0.75) < 1e-9

