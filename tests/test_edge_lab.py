"""Tests for edge_lab: no lookahead, cost accounting, strategy contracts."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from edge_lab import engine
from edge_lab.strategies import REGISTRY, open_range_breakout


def _bars(n=3000, seed=0, freq="15min", drift=0.0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2022-01-01", periods=n, freq=freq, tz="UTC")
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.003, n)))
    high = close * (1 + rng.uniform(0, 0.002, n))
    low = close * (1 - rng.uniform(0, 0.002, n))
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close,
                         "volume": 1.0}, index=idx)


ZERO = engine.Costs(fee=0, slippage=0, funding_per_8h=0)


def test_position_applies_to_next_bar_only():
    b = _bars(10)
    pos = pd.Series(0.0, index=b.index)
    pos.iloc[3] = 1.0                       # decided at close of bar 3
    res = engine.run(b, pos, ZERO)
    ret = b["close"].pct_change()
    assert res["gross"].iloc[3] == 0.0
    assert res["gross"].iloc[4] == pytest.approx(ret.iloc[4])
    assert res["gross"].iloc[5] == 0.0


def test_perfect_foresight_is_impossible():
    """A strategy that 'knows' bar t's return at bar t must not profit from it."""
    b = _bars(2000)
    cheat = np.sign(b["close"].pct_change()).fillna(0)     # same-bar sign
    res = engine.run(b, cheat, ZERO)
    assert abs(res["net"].mean()) < 5e-4                   # ~random, not ~|ret|


def test_costs_charged_per_side_on_fill_bar():
    b = _bars(10)
    pos = pd.Series(0.0, index=b.index)
    pos.iloc[2:5] = 1.0                     # enter at 2, exit at 5
    res = engine.run(b, pos, engine.Costs(fee=0.001, slippage=0.0, funding_per_8h=0))
    assert res["cost"].iloc[3] == pytest.approx(0.001)
    assert res["cost"].iloc[6] == pytest.approx(0.001)
    assert res["cost"].sum() == pytest.approx(0.002)


def test_trades_and_metrics():
    b = _bars(500)
    pos = pd.Series(0.0, index=b.index)
    pos.iloc[10:20] = 1.0
    pos.iloc[50:60] = -1.0
    res = engine.run(b, pos, ZERO)
    assert len(engine.trades(res)) == 2
    m = engine.metrics(res)
    assert m["trades"] == 2 and 0 <= m["win_rate"] <= 1


def test_gate():
    good = {"trades": 400, "profit_factor": 1.5, "max_dd": -0.1, "sharpe": 1.5}
    assert engine.passes_gate(good)
    assert not engine.passes_gate({**good, "trades": 100})
    assert not engine.passes_gate({**good, "max_dd": -0.3})


@pytest.mark.parametrize("name", list(REGISTRY))
def test_strategies_return_bounded_causal_positions(name):
    fn, tf, grid = REGISTRY[name]
    b = _bars(3000, freq="15min")
    for params in grid[:2]:
        pos = fn(b, **params)
        assert pos.index.equals(b.index)
        assert pos.abs().max() <= 1.0 + 1e-9
        # Causality: truncating the future must not change past positions.
        pos_cut = fn(b.iloc[:2000], **params)
        assert np.allclose(pos.iloc[:1900].to_numpy(), pos_cut.iloc[:1900].to_numpy())


def test_orb_flat_at_day_end():
    b = _bars(96 * 30, freq="15min", drift=0.0005)
    pos = open_range_breakout(b, k=0.3)
    last = b.index.floor("1D") != pd.Series(b.index.floor("1D")).shift(-1).to_numpy()
    assert (pos[last] == 0).all()
