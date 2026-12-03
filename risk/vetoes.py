"""
vetoes.py — Hard veto layer between the Trader agent and the risk manager.

A veto blocks a trade outright, whatever the conviction. The idea: a single
strong red flag should beat an averaged consensus. Conviction scoring answers
"how sure are we?"; vetoes answer "is there a reason we must not do this?".

ZERO LLM calls. Every input is data the pipeline already produced
(analyst outputs, market regime, the OHLCV rows in the daily snapshot), so the
layer is deterministic and replays for free on cached backtests.

Vetoes:
    analyst_dissent  One analyst opposes the trade direction with high confidence.
    counter_regime   BUY in a BEAR regime, or SELL in a BULL regime.
    chase            The last bar already moved > N x ATR14 in the trade direction,
                     so entering at that close means buying the spike.

Each veto can be disabled in config.yaml (``vetoes`` section).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

_DEFAULTS: dict = {
    "enabled": True,
    "analyst_dissent_min_confidence": 0.75,
    "block_counter_regime": True,
    "chase_max_atr_move": 2.0,
}


@dataclass(frozen=True)
class Veto:
    """One reason a trade is blocked. ``code`` is stable and machine-readable."""

    code: str
    detail: str


def _settings(cfg_vetoes: dict | None) -> dict:
    merged = dict(_DEFAULTS)
    if cfg_vetoes:
        merged.update(cfg_vetoes)
    return merged


def compute_atr(rows: list[dict], period: int = 14) -> float | None:
    """Simple ATR: mean True Range over the last *period* bars.

    *rows* are snapshot OHLCV dicts (oldest first) with high/low/close keys.
    Needs period + 1 rows (the first bar only supplies a previous close).
    Returns None when there is not enough valid data.
    """
    if len(rows) < period + 1:
        return None
    window = rows[-(period + 1):]
    trs: list[float] = []
    for prev, cur in zip(window, window[1:]):
        try:
            high, low = float(cur["high"]), float(cur["low"])
            prev_close = float(prev["close"])
        except (KeyError, TypeError, ValueError):
            return None
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    atr = sum(trs) / len(trs)
    return atr if atr > 0 else None


def check_vetoes(
    decision: str,
    *,
    analyst_outputs: dict[str, dict],
    regime: str,
    ohlcv_rows: list[dict] | None,
    cfg_vetoes: dict | None = None,
) -> list[Veto]:
    """Return every veto that fires for this trade. Empty list = no veto.

    Args:
        decision: "BUY" or "SELL" (HOLD never reaches this layer).
        analyst_outputs: {"news": {...}, "technical": {...}, "fundamentals": {...}}
            as produced by ``asdict(AnalystOutput)``.
        regime: "BULL" | "BEAR" | "NEUTRAL".
        ohlcv_rows: snapshot["ohlcv_20d"] — oldest first, last row is the entry bar.
        cfg_vetoes: the ``vetoes`` section of config.yaml.
    """
    s = _settings(cfg_vetoes)
    if not s.get("enabled", True) or decision not in ("BUY", "SELL"):
        return []

    direction = 1 if decision == "BUY" else -1
    vetoes: list[Veto] = []

    # 1. Analyst dissent — one confident opposing analyst blocks the trade.
    min_conf = s.get("analyst_dissent_min_confidence")
    if min_conf is not None:
        for name, out in (analyst_outputs or {}).items():
            try:
                signal = int(out.get("signal", 0))
                conf = float(out.get("confidence", 0.0))
            except (TypeError, ValueError):
                continue
            if signal == -direction and conf >= float(min_conf):
                vetoes.append(Veto(
                    code="analyst_dissent",
                    detail=f"{name} analyst opposes {decision} "
                           f"(signal={signal}, confidence={conf:.2f})",
                ))

    # 2. Counter-regime — no longs into a confirmed bear market (and vice versa).
    if s.get("block_counter_regime"):
        if (decision == "BUY" and regime == "BEAR") or (decision == "SELL" and regime == "BULL"):
            vetoes.append(Veto(
                code="counter_regime",
                detail=f"{decision} against {regime} regime",
            ))

    # 3. Chase — the entry bar already made an outsized move our way.
    max_atr_move = s.get("chase_max_atr_move")
    if max_atr_move is not None and ohlcv_rows and len(ohlcv_rows) >= 2:
        atr = compute_atr(ohlcv_rows)
        try:
            move = float(ohlcv_rows[-1]["close"]) - float(ohlcv_rows[-2]["close"])
        except (KeyError, TypeError, ValueError):
            move = 0.0
        if atr is not None and move * direction > float(max_atr_move) * atr:
            vetoes.append(Veto(
                code="chase",
                detail=f"last bar moved {move:+.2f} = {abs(move) / atr:.1f}x ATR14 "
                       f"(limit {float(max_atr_move):.1f}x)",
            ))

    return vetoes
