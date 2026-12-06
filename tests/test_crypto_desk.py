"""Tests for the crypto paper desk: next-open fills, fees, exits, Claude blocks, replay."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from desk import crypto as C


def _bars(closes, start="2026-11-01", closed_all=True):
    idx = pd.date_range(start, periods=len(closes), freq="1h", tz="UTC")
    c = np.asarray(closes, dtype=float)
    o = np.r_[c[0], c[:-1]]
    df = pd.DataFrame({"open": o, "high": np.maximum(o, c), "low": np.minimum(o, c),
                       "close": c, "volume": 1.0, "closed": True}, index=idx)
    if not closed_all:
        df.iloc[-1, df.columns.get_loc("closed")] = False
    return df


def _state(start_ts):
    s = {"last_bar": C._iso(start_ts), "btc_start": 100.0, "blocks": [], "skipped": [],
         "books": {b: C._new_book() for b in C.BOOKS}}
    return s


def _universe(breakout_sym="ETHUSDT"):
    flat = [100.0] * 130
    up = [100.0] * 125 + [105, 106, 107, 108, 109]        # breaks the 120h high at index 125
    down = up + [90] * 3                                  # collapses under the 24h low
    bars = {s: _bars(flat + [100.0] * 3) for s in C.SYMBOLS}
    bars[breakout_sym] = _bars(down)
    return bars


@pytest.fixture(autouse=True)
def tmp_state(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "crypto.json")


def test_breakout_fills_next_open_and_exits_with_fees():
    bars = _universe()
    st = _state(bars["BTCUSDT"].index[124])
    C.process(st, bars)
    rules = st["books"]["rules"]
    assert len(rules["trades"]) == 1
    tr = rules["trades"][0]
    eth = bars["ETHUSDT"]
    assert tr["entry_time"] == C._iso(eth.index[126])                       # signal at 125 → fill 126 open
    assert tr["entry_price"] == pytest.approx(eth["open"].iloc[126] * (1 + C.SLIP), rel=1e-6)
    assert tr["cost"] == pytest.approx(C.CAPITAL / C.MAX_POSITIONS)
    # exit: close 90 at 130 < 24h low → fill at 131 open (=90) minus slippage, minus fee
    assert tr["exit_price"] == pytest.approx(90 * (1 - C.SLIP), rel=1e-6)
    qty = 20 * (1 - C.FEE) / tr["entry_price"]
    assert tr["proceeds"] == pytest.approx(qty * tr["exit_price"] * (1 - C.FEE), rel=1e-4)
    assert rules["cash"] == pytest.approx(C.CAPITAL - 20 + tr["proceeds"], rel=1e-6)


def test_claude_block_skips_entry_but_rules_trade():
    bars = _universe()
    st = _state(bars["BTCUSDT"].index[124])
    st["blocks"].append({"symbol": "ETHUSDT", "from": "2026-11-01T00:00Z", "until": "2026-12-01T00:00Z",
                         "reason": "test"})
    C.process(st, bars)
    assert len(st["books"]["rules"]["trades"]) == 1
    assert st["books"]["claude"]["trades"] == [] and st["books"]["claude"]["positions"] == {}
    assert st["skipped"] and st["skipped"][0]["symbol"] == "ETHUSDT"


def test_replay_is_idempotent_and_ignores_open_bar():
    bars = _universe()
    bars = {s: df.assign(closed=[True] * (len(df) - 1) + [False]) for s, df in bars.items()}
    st = _state(bars["BTCUSDT"].index[124])
    n1 = C.process(st, bars)
    n2 = C.process(st, bars)
    assert n2 == 0 and n1 == len(bars["ETHUSDT"]) - 1 - 125
    assert st["last_bar"] == C._iso(bars["ETHUSDT"].index[-2])


def test_position_cap():
    bars = {s: _bars([100.0] * 125 + [110, 111, 112]) for s in C.SYMBOLS}
    st = _state(bars["BTCUSDT"].index[124])
    C.process(st, bars)
    assert len(st["books"]["rules"]["positions"]) == C.MAX_POSITIONS


def test_export(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(C, "_btc_curve", lambda state, times: {t: 100.0 for t in times})
    bars = _universe()
    st = _state(bars["BTCUSDT"].index[124])
    st["books"]["rules"]["equity"].append({"time": st["last_bar"], "equity": 100.0})
    st["books"]["claude"]["equity"].append({"time": st["last_bar"], "equity": 100.0})
    C.process(st, bars)
    C.save_state(st)
    names = {p.name for p in C.export()}
    assert names == {"crypto_equity.csv", "crypto_trades.csv", "crypto_positions.csv", "crypto_blocks.csv"}
    eq = pd.read_csv(tmp_path / "out" / "crypto_equity.csv")
    assert {"rules_equity", "claude_equity", "btc_equity"} <= set(eq.columns)
