"""
edge_lab/engine.py — Vectorized, cost-aware bar backtester.

Convention (no lookahead):
    A strategy returns a target position series ``pos`` in [-1, 1], decided on
    the CLOSE of bar t using data up to and including bar t. It is held over
    bar t+1: strat_ret[t+1] = pos[t] * (close[t+1] / close[t] - 1).

Costs (charged on every position change, as a fraction of notional):
    fee       taker fee per side (Binance USDT-M VIP0 taker = 0.05%)
    slippage  extra adverse fill per side
    funding   perpetual funding, charged on |pos| per 8h held (conservative:
              always a cost, never a credit)

Position size is 1x notional (no leverage). Drawdowns scale with leverage.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Costs:
    fee: float = 0.0005
    slippage: float = 0.0002
    funding_per_8h: float = 0.0001


def run(bars: pd.DataFrame, pos: pd.Series, costs: Costs = Costs()) -> pd.DataFrame:
    """Return a frame with per-bar pos, gross, cost and net returns."""
    pos = pos.reindex(bars.index).fillna(0.0).clip(-1, 1)
    ret = bars["close"].pct_change().fillna(0.0)
    held = pos.shift(1).fillna(0.0)                     # position during bar t
    gross = held * ret
    turnover = pos.diff().abs().fillna(pos.abs())        # change decided at close t
    bar_hours = (bars.index[1] - bars.index[0]).total_seconds() / 3600 if len(bars) > 1 else 0
    funding = held.abs() * costs.funding_per_8h * (bar_hours / 8)
    trade_cost = (turnover * (costs.fee + costs.slippage)).shift(1).fillna(0.0)  # paid when filled (t+1)
    net = gross - trade_cost - funding
    return pd.DataFrame({"pos": held, "gross": gross, "cost": trade_cost + funding, "net": net})


def trades(res: pd.DataFrame) -> pd.Series:
    """Net return of each trade (a run of constant non-zero position sign)."""
    sign = np.sign(res["pos"])
    new = (sign != sign.shift(1)).cumsum()
    active = sign != 0
    if not active.any():
        return pd.Series(dtype=float)
    # Compound net returns within each trade.
    g = (1 + res.loc[active, "net"]).groupby(new[active]).prod() - 1
    return g


def metrics(res: pd.DataFrame) -> dict:
    net = res["net"]
    if len(net) < 2:
        return {}
    equity = (1 + net).cumprod()
    days = (res.index[-1] - res.index[0]).total_seconds() / 86400
    daily = net.resample("1D").apply(lambda r: (1 + r).prod() - 1)
    t = trades(res)
    wins, losses = t[t > 0], t[t <= 0]
    dd = equity / equity.cummax() - 1
    years = max(days / 365.25, 1e-9)
    return {
        "trades": int(len(t)),
        "trades_per_week": round(len(t) / max(days / 7, 1e-9), 1),
        "win_rate": round(len(wins) / len(t), 3) if len(t) else 0.0,
        "profit_factor": round(wins.sum() / -losses.sum(), 2) if losses.sum() < 0 else float("inf"),
        "avg_trade_bps": round(t.mean() * 1e4, 1) if len(t) else 0.0,
        "total_return": round(equity.iloc[-1] - 1, 3),
        "cagr": round(equity.iloc[-1] ** (1 / years) - 1, 3) if equity.iloc[-1] > 0 else -1.0,
        "sharpe": round(daily.mean() / daily.std() * np.sqrt(365), 2) if daily.std() > 0 else 0.0,
        "max_dd": round(dd.min(), 3),
        "exposure": round((res["pos"] != 0).mean(), 3),
        "cost_share": round(res["cost"].sum() / max(res["gross"].abs().sum(), 1e-12), 3),
    }


# Pre-registered gate (set BEFORE looking at out-of-sample results).
GATE = {"min_trades": 300, "min_profit_factor": 1.3, "max_dd": -0.20, "min_sharpe": 1.0}


def passes_gate(m: dict) -> bool:
    return (
        bool(m)
        and m["trades"] >= GATE["min_trades"]
        and m["profit_factor"] >= GATE["min_profit_factor"]
        and m["max_dd"] >= GATE["max_dd"]
        and m["sharpe"] >= GATE["min_sharpe"]
    )
