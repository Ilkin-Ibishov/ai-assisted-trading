"""Tests for the Claude paper desk: fills at next open, stops, exits, risk, export."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from desk import ledger as L
from desk import session as S


def _df(dates, close, low=None, open_=None):
    close = np.asarray(close, dtype=float)
    open_ = close if open_ is None else np.asarray(open_, dtype=float)
    low = np.minimum(open_, close) * 0.995 if low is None else np.asarray(low, dtype=float)
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.005, "low": low,
                         "close": close, "volume": 1e6}, index=dates)


def _universe_bars(n=260, end="2026-12-04"):
    dates = pd.bdate_range(end=end, periods=n)
    rng = np.random.default_rng(1)
    bars = {}
    for t in ["AAPL", "MSFT", "JPM", "SPY"]:
        bars[t] = _df(dates, 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.01, n))))
    bars["^VIX"] = _df(dates, np.full(n, 15.0))
    return bars


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "STATE_DIR", tmp_path)
    monkeypatch.setattr(L, "LEDGER_PATH", tmp_path / "ledger.json")
    monkeypatch.setattr(S, "SNAP_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(S, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(S, "sector_of", lambda t: {"AAPL": "Tech", "MSFT": "Tech"}.get(t, "Fin"))
    monkeypatch.setattr(S, "_universe", lambda cfg: ["AAPL", "MSFT", "JPM"])
    return tmp_path


def _decision(t, conv=8, action="BUY", **kw):
    return {"ticker": t, "action": action, "conviction": conv, "hold_days": 5,
            "analysts": {"news": {"signal": 1, "confidence": 0.7},
                         "technical": {"signal": 1, "confidence": 0.6},
                         "fundamentals": {"signal": 0, "confidence": 0.5}},
            "thesis": "test", **kw}


def test_first_prepare_creates_flat_ledger(desk):
    snap = S.prepare(_universe_bars())
    led = L.load(L.LEDGER_PATH)
    assert led["cash"] == L.START_CAPITAL and led["last_processed"] == snap["as_of"]
    assert snap["processed_dates"] == [] and len(led["equity"]) == 1
    assert set(snap["tickers"]) == {"AAPL", "MSFT", "JPM"}


def test_decide_sizes_and_fills_next_open(desk):
    bars = _universe_bars()
    snap = S.prepare(bars)
    res = S.decide({"as_of": snap["as_of"], "decisions": [_decision("AAPL", conv=8)]}, bars)
    assert res[0]["status"] == "approved" and res[0]["dollars"] == pytest.approx(400.0)

    # Next bar: open 101 → fill at 101 * (1 + slippage)
    nxt = pd.bdate_range(start=bars["SPY"].index[-1], periods=2)[1:]
    for t, df in bars.items():
        last = float(df["close"].iloc[-1])
        o = 101.0 if t == "AAPL" else last
        bars[t] = pd.concat([df, _df(nxt, [o], open_=[o])])
    snap2 = S.prepare(bars)
    p = snap2["positions"]["AAPL"]
    assert p["entry_price"] == pytest.approx(101.0 * (1 + L.SLIPPAGE))
    assert p["shares"] == int(400 // p["entry_price"])
    assert p["stop_price"] < p["entry_price"]


def test_stale_decisions_refused(desk):
    snap = S.prepare(_universe_bars())
    with pytest.raises(SystemExit):
        S.decide({"as_of": "2020-01-01", "decisions": []})


def test_risk_rules_reject(desk):
    bars = _universe_bars()
    snap = S.prepare(bars)
    res = S.decide({"as_of": snap["as_of"], "decisions": [
        _decision("AAPL", conv=4),                         # below min conviction
        _decision("MSFT", conv=8),                         # ok
        _decision("AAPL", conv=9),                         # same sector as MSFT
        _decision("JPM", action="SELL"),                   # long only
        _decision("JPM", conv=8, analysts={"news": {"signal": -1, "confidence": 0.9}}),  # veto
    ]}, bars)
    st = [(r["ticker"], r["status"]) for r in res]
    assert st == [("AAPL", "rejected"), ("MSFT", "approved"), ("AAPL", "rejected"),
                  ("JPM", "rejected"), ("JPM", "vetoed")]


def test_stop_gap_and_intraday_and_time_exit(desk):
    dates = pd.bdate_range("2026-01-05", periods=8)
    led = L.new_ledger("2026-01-02")
    led["last_processed"] = "2026-01-02"
    led["spy_start_close"] = 100.0
    led["cash"] -= 1000
    base = {"shares": 10, "entry_price": 100.0, "entry_date": "2026-01-02", "stop_price": 95.0,
            "initial_stop": 95.0, "hold_days_target": 10, "days_held": 0, "conviction": 8,
            "thesis": "t"}
    led["positions"] = {"GAP": {**base, "trade_id": 1}, "LOW": {**base, "trade_id": 2},
                        "FLAT": {**base, "trade_id": 3}}
    bars = {
        "SPY": _df(dates, np.full(8, 100.0)),
        "GAP": _df(dates, [90] * 8, open_=[90] * 8),                 # gaps under stop
        "LOW": _df(dates, [99] * 8, low=[94] + [98] * 7),            # wick through stop
        "FLAT": _df(dates, [99.5] * 8, low=[99] * 8),                # dead money
    }
    L.process_bars(led, bars, {"breakeven_trigger_r": 1.0, "time_stop_days": 3,
                               "time_stop_max_return": 0.0})
    by = {t["ticker"]: t for t in led["trades"]}
    assert by["GAP"]["exit_reason"] == "stop_loss" and by["GAP"]["exit_price"] == pytest.approx(90 * (1 - L.SLIPPAGE))
    assert by["LOW"]["exit_price"] == pytest.approx(95 * (1 - L.SLIPPAGE))
    assert by["FLAT"]["exit_reason"] == "time_stop" and by["FLAT"]["days_held"] == 3
    assert led["positions"] == {}
    assert led["equity"][-1]["equity"] == pytest.approx(led["cash"])


def test_breakeven_ratchet_then_breakeven_stop(desk):
    dates = pd.bdate_range("2026-01-05", periods=3)
    led = L.new_ledger("2026-01-02")
    led.update(last_processed="2026-01-02", spy_start_close=100.0)
    led["positions"] = {"UP": {"trade_id": 1, "shares": 10, "entry_price": 100.0, "entry_date": "2026-01-02",
                               "stop_price": 95.0, "initial_stop": 95.0, "hold_days_target": 10,
                               "days_held": 0, "conviction": 8, "thesis": "t"}}
    bars = {"SPY": _df(dates, [100] * 3),
            "UP": _df(dates, [106, 103, 101], low=[104, 101, 99.5])}
    L.process_bars(led, bars, {"breakeven_trigger_r": 1.0, "time_stop_days": None,
                               "time_stop_max_return": None})
    assert led["trades"][0]["exit_reason"] == "breakeven_stop"
    assert led["trades"][0]["exit_price"] == pytest.approx(100 * (1 - L.SLIPPAGE))


def test_kill_switch(desk):
    dates = pd.bdate_range("2026-01-05", periods=2)
    led = L.new_ledger("2026-01-02")
    led.update(last_processed="2026-01-02", spy_start_close=100.0, cash=0.0)
    led["positions"] = {"X": {"trade_id": 1, "shares": 100, "entry_price": 100.0, "entry_date": "2026-01-02",
                              "stop_price": 1.0, "initial_stop": 1.0, "hold_days_target": 10,
                              "days_held": 0, "conviction": 8, "thesis": "t"}}
    bars = {"SPY": _df(dates, [100, 100]), "X": _df(dates, [100, 80], low=[99, 79])}
    L.process_bars(led, bars, {"time_stop_days": None, "time_stop_max_return": None})
    assert led["kill_switch"] is True


def test_export_writes_csvs(desk):
    bars = _universe_bars()
    snap = S.prepare(bars)
    S.decide({"as_of": snap["as_of"], "decisions": [_decision("JPM", sources=["https://x.y"])]}, bars)
    paths = S.export()
    names = {p.name for p in paths}
    assert names == {"equity.csv", "positions.csv", "trades.csv", "decisions.csv", "pending.csv",
                     "no_veto_trades.csv", "signals.csv"}
    dec = pd.read_csv(desk / "out" / "decisions.csv")
    assert dec.loc[0, "ticker"] == "JPM" and dec.loc[0, "status"] == "approved"
    assert "x.y" in dec.loc[0, "sources"]
    assert "AAPL" in S.snapshot_markdown(json.loads((desk / "snapshot.json").read_text()))


def test_shadow_book_takes_vetoed_trades(desk):
    """The no-veto book enters what the vetoes block, so their value can be measured."""
    bars = _universe_bars()
    snap = S.prepare(bars)
    res = S.decide({"as_of": snap["as_of"], "decisions": [
        _decision("JPM", conv=8, analysts={"news": {"signal": -1, "confidence": 0.9}}),
        _decision("AAPL", conv=8),
    ]}, bars)
    assert [r["status"] for r in res] == ["vetoed", "approved"]
    assert all(r["shadow"] == "entered" for r in res)
    led = L.load()
    assert {o["ticker"] for o in led["pending"]} == {"AAPL"}
    assert {o["ticker"] for o in led["shadow"]["pending"]} == {"JPM", "AAPL"}

    nxt = pd.bdate_range(start=bars["SPY"].index[-1], periods=2)[1:]
    for t, df in bars.items():
        last = float(df["close"].iloc[-1])
        bars[t] = pd.concat([df, _df(nxt, [last], open_=[last])])
    S.prepare(bars)
    led = L.load()
    assert set(led["positions"]) == {"AAPL"} and set(led["shadow"]["positions"]) == {"JPM", "AAPL"}
    S.export()
    eq = pd.read_csv(desk / "out" / "equity.csv")
    assert "no_veto_equity" in eq.columns and eq["no_veto_equity"].notna().all()


def test_signal_scoring_and_export(desk):
    bars = _universe_bars()
    snap = S.prepare(bars)
    S.decide({"as_of": snap["as_of"], "decisions": [
        _decision("JPM", action="HOLD", analysts={"news": {"signal": 1, "confidence": 0.7},
                                                   "technical": {"signal": -1, "confidence": 0.6},
                                                   "fundamentals": {"signal": 0, "confidence": 0.5}}),
    ]}, bars)
    # five more bars: JPM rises 1% a day, SPY flat
    nxt = pd.bdate_range(start=bars["SPY"].index[-1], periods=6)[1:]
    for t, df in bars.items():
        last = float(df["close"].iloc[-1])
        closes = [last * 1.01 ** (k + 1) for k in range(5)] if t == "JPM" else [last] * 5
        bars[t] = pd.concat([df, _df(nxt, closes, open_=closes)])
    S.prepare(bars)
    led = L.load()
    d = [x for x in led["decisions"] if x["ticker"] == "JPM"][0]
    assert d["ret_1d"] == pytest.approx(0.01, abs=1e-4) and d["ret_5d"] == pytest.approx(1.01 ** 5 - 1, abs=1e-4)
    assert d["spy_ret_5d"] == pytest.approx(0.0, abs=1e-6)
    S.export()
    sig = pd.read_csv(desk / "out" / "signals.csv")
    assert set(sig.analyst) == {"news", "technical"}
    news = sig[sig.analyst == "news"].iloc[0]
    tech = sig[sig.analyst == "technical"].iloc[0]
    assert news.hit_1d == 1 and news.hit_5d == 1 and news.hit_5d_excess == 1
    assert tech.hit_5d == 0
