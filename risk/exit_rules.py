"""
exit_rules.py — Rule-based exits for open positions, shared by backtest and live.

One pure function decides, for one position at one price, whether to exit and
why, or whether to ratchet the stop. Backtest (daily closes) and the live
scheduler (intraday prices) both call it, so a backtest result describes the
same exit logic that runs on the broker.

Rules, in priority order:
    stop_loss       Price crossed the stop (initial ATR/fixed stop).
    breakeven_stop  Price crossed a stop that had already been raised to entry.
    hold_days       Position reached the trader's hold_days target.
    time_stop       After N trading days the trade is still not working
                    (return <= threshold): free the capital instead of waiting.
    (ratchet)       No exit, but price has gained >= trigger x initial risk,
                    so the stop moves to entry: a winner cannot become a loser.

ZERO LLM calls. Configured in config.yaml (``exits`` section).
"""

from __future__ import annotations

from dataclasses import dataclass

_DEFAULTS: dict = {
    "breakeven_trigger_r": 1.0,
    "time_stop_days": 3,
    "time_stop_max_return": 0.0,
}


@dataclass(frozen=True)
class ExitDecision:
    """``exit_reason`` set → close the position. ``new_stop`` set → move the stop."""

    exit_reason: str | None = None
    new_stop: float | None = None


def _settings(cfg_exits: dict | None) -> dict:
    merged = dict(_DEFAULTS)
    if cfg_exits:
        merged.update(cfg_exits)
    return merged


def evaluate_exit(
    *,
    direction: str,
    entry_price: float,
    stop_price: float | None,
    price: float,
    days_held: int,
    hold_days_target: int | None,
    cfg_exits: dict | None = None,
    time_exits_allowed: bool = True,
) -> ExitDecision:
    """Decide what to do with one open position.

    Args:
        direction: "BUY" (long) or "SELL" (short) — the entry direction.
        entry_price: Fill price at entry.
        stop_price: Current stop (may already have been ratcheted to entry).
        price: Current price (daily close in backtest, last trade in live).
        days_held: Trading sessions completed since entry (0 on the entry day).
        hold_days_target: Trader's hold target; None or <= 0 disables it.
        cfg_exits: The ``exits`` section of config.yaml.
        time_exits_allowed: False suppresses hold_days/time_stop (live monitor
            only allows them near the close, to match backtest close-based exits).
    """
    s = _settings(cfg_exits)
    if entry_price <= 0 or price <= 0:
        return ExitDecision()

    sign = 1 if direction == "BUY" else -1
    pnl_pct = (price - entry_price) / entry_price * sign

    # 1. Stop (initial or breakeven).
    if stop_price is not None and (price - stop_price) * sign <= 0:
        at_or_past_entry = (stop_price - entry_price) * sign >= 0
        return ExitDecision(exit_reason="breakeven_stop" if at_or_past_entry else "stop_loss")

    if time_exits_allowed:
        # 2. Hold target reached.
        if hold_days_target and hold_days_target > 0 and days_held >= hold_days_target:
            return ExitDecision(exit_reason="hold_days")

        # 3. Time stop — dead money.
        t_days = s.get("time_stop_days")
        t_max = s.get("time_stop_max_return")
        if t_days is not None and t_max is not None and days_held >= int(t_days) \
                and pnl_pct <= float(t_max):
            return ExitDecision(exit_reason="time_stop")

    # 4. Breakeven ratchet — only while the stop is still on the loss side.
    trigger_r = s.get("breakeven_trigger_r")
    if trigger_r is not None and stop_price is not None:
        risk_per_share = (entry_price - stop_price) * sign
        if risk_per_share > 0:
            gain_per_share = (price - entry_price) * sign
            if gain_per_share >= float(trigger_r) * risk_per_share:
                return ExitDecision(new_stop=round(entry_price, 2))

    return ExitDecision()
