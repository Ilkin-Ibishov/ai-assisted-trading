"""
edge_lab/strategies.py — Classic, well-documented edge hypotheses.

Each strategy: f(bars, **params) -> target position series in [-1, 1],
computed only from data up to the current bar (the engine applies it on the
next bar). Each has a small parameter grid; a large grid is how overfitting
happens, so grids are deliberately coarse.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _atr(bars: pd.DataFrame, n: int) -> pd.Series:
    prev = bars["close"].shift(1)
    tr = pd.concat([bars["high"] - bars["low"],
                    (bars["high"] - prev).abs(),
                    (bars["low"] - prev).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def donchian_breakout(bars: pd.DataFrame, entry: int = 55, exit: int = 20,
                      long_only: bool = False) -> pd.Series:
    """Turtle-style trend following: enter on N-bar breakout, exit on M-bar opposite break."""
    hi_e = bars["high"].rolling(entry).max().shift(1)
    lo_e = bars["low"].rolling(entry).min().shift(1)
    hi_x = bars["high"].rolling(exit).max().shift(1)
    lo_x = bars["low"].rolling(exit).min().shift(1)
    c = bars["close"].to_numpy()
    he, le, hx, lx = (s.to_numpy() for s in (hi_e, lo_e, hi_x, lo_x))
    pos = np.zeros(len(c))
    cur = 0.0
    for i in range(len(c)):
        if np.isnan(he[i]):
            continue
        if cur == 0:
            if c[i] > he[i]:
                cur = 1.0
            elif c[i] < le[i] and not long_only:
                cur = -1.0
        elif cur > 0 and c[i] < lx[i]:
            cur = 0.0
        elif cur < 0 and c[i] > hx[i]:
            cur = 0.0
        pos[i] = cur
    return pd.Series(pos, index=bars.index)


def ts_momentum(bars: pd.DataFrame, lookback: int = 30, vol_target: bool = True,
                long_only: bool = False) -> pd.Series:
    """Time-series momentum: hold the sign of the trailing return."""
    r = bars["close"].pct_change(lookback)
    pos = np.sign(r)
    if long_only:
        pos = pos.clip(lower=0)
    if vol_target:
        vol = bars["close"].pct_change().rolling(lookback).std()
        scale = (vol.rolling(lookback * 4).median() / vol).clip(upper=1.0)
        pos = pos * scale
    return pos.fillna(0.0)


def zscore_reversion(bars: pd.DataFrame, window: int = 48, entry_z: float = 2.0,
                     exit_z: float = 0.5, trend_filter: int = 0) -> pd.Series:
    """Fade stretched moves back to the rolling mean.

    trend_filter > 0: only fade in the direction of the longer trend
    (buy dips in an uptrend, sell rips in a downtrend).
    """
    c = bars["close"]
    z = ((c - c.rolling(window).mean()) / c.rolling(window).std()).to_numpy()
    trend = np.sign(c - c.rolling(trend_filter).mean()).to_numpy() if trend_filter else None
    pos = np.zeros(len(c))
    cur = 0.0
    for i in range(len(c)):
        if np.isnan(z[i]):
            continue
        if cur == 0:
            if z[i] < -entry_z and (trend is None or trend[i] > 0):
                cur = 1.0
            elif z[i] > entry_z and (trend is None or trend[i] < 0):
                cur = -1.0
        elif cur > 0 and z[i] > -exit_z:
            cur = 0.0
        elif cur < 0 and z[i] < exit_z:
            cur = 0.0
        pos[i] = cur
    return pd.Series(pos, index=bars.index)


def open_range_breakout(bars: pd.DataFrame, k: float = 0.5, atr_days: int = 10,
                        long_only: bool = False) -> pd.Series:
    """Daily volatility breakout: trade a break of today's UTC open +/- k x daily ATR,
    flat at the end of the UTC day. Intraday bars required."""
    daily = bars.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last"})
    d_atr = _atr(daily, atr_days).shift(1)           # yesterday's ATR, known at today's open
    day = bars.index.floor("1D")
    d_open = daily["open"].reindex(day).to_numpy()
    band = (k * d_atr).reindex(day).to_numpy()
    c = bars["close"].to_numpy()
    last_bar_of_day = np.r_[day[1:] != day[:-1], True]
    pos = np.zeros(len(c))
    cur = 0.0
    for i in range(len(c)):
        if i > 0 and day[i] != day[i - 1]:
            cur = 0.0
        if not np.isnan(band[i]) and cur == 0:
            if c[i] > d_open[i] + band[i]:
                cur = 1.0
            elif c[i] < d_open[i] - band[i] and not long_only:
                cur = -1.0
        pos[i] = 0.0 if last_bar_of_day[i] else cur
    return pd.Series(pos, index=bars.index)


def buy_and_hold(bars: pd.DataFrame) -> pd.Series:
    return pd.Series(1.0, index=bars.index)


# name -> (function, bar timeframe, coarse grid)
REGISTRY: dict[str, tuple] = {
    "donchian": (donchian_breakout, "1h", [
        {"entry": e, "exit": x, "long_only": lo}
        for e in (24, 55, 120) for x in (12, 24) for lo in (False, True) if x < e]),
    "donchian_4h": (donchian_breakout, "4h", [
        {"entry": e, "exit": x, "long_only": lo}
        for e in (20, 55) for x in (10, 20) for lo in (False, True) if x < e]),
    "tsmom": (ts_momentum, "4h", [
        {"lookback": lb, "long_only": lo} for lb in (12, 42, 90) for lo in (False, True)]),
    "zrev_15m": (zscore_reversion, "15min", [
        {"window": w, "entry_z": z, "trend_filter": tf}
        for w in (48, 96) for z in (2.0, 2.5) for tf in (0, 960)]),
    "orb": (open_range_breakout, "15min", [
        {"k": k, "long_only": lo} for k in (0.3, 0.5, 0.8) for lo in (False, True)]),
    "buy_hold": (buy_and_hold, "1D", [{}]),
}
