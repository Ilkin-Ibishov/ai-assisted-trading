"""
desk/ledger.py — Simulated paper account: fills, exits, equity, kill switch.

Execution model (no lookahead):
    A decision made on as-of date D (using bars through D's close) becomes a
    pending order, filled at the OPEN of the next trading day, plus slippage.
    Each later bar: a gap below the stop exits at the open; a low through the
    stop exits at the stop; otherwise the shared exit rules (risk/exit_rules.py)
    are applied to the close (breakeven ratchet, hold_days, time_stop).
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from risk.exit_rules import evaluate_exit

STATE_DIR = Path(__file__).resolve().parent / "state"
LEDGER_PATH = STATE_DIR / "ledger.json"
SLIPPAGE = 0.0005          # 5 bps per side
START_CAPITAL = 10_000.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_ledger(start_date: str, capital: float = START_CAPITAL) -> dict:
    return {
        "created_at": _now(), "start_date": start_date, "start_capital": capital,
        "cash": capital, "peak_equity": capital, "kill_switch": False,
        "last_processed": None, "spy_start_close": None,
        "positions": {}, "pending": [], "trades": [], "equity": [], "decisions": [],
        "next_trade_id": 1,
    }


def load(path: Path | None = None) -> dict | None:
    path = path or LEDGER_PATH
    return json.loads(path.read_text()) if path.exists() else None


def save(ledger: dict, path: Path | None = None) -> None:
    path = path or LEDGER_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, indent=1, default=str))
    tmp.replace(path)


def equity_at(ledger: dict, prices: dict[str, float]) -> float:
    return ledger["cash"] + sum(p["shares"] * prices.get(t, p["entry_price"])
                                for t, p in ledger["positions"].items())


def _close_position(ledger: dict, ticker: str, date: str, price: float, reason: str) -> None:
    p = ledger["positions"].pop(ticker)
    fill = round(price * (1 - SLIPPAGE), 4)
    ledger["cash"] += p["shares"] * fill
    pnl = p["shares"] * (fill - p["entry_price"])
    ledger["trades"].append({
        "trade_id": p["trade_id"], "ticker": ticker, "entry_date": p["entry_date"],
        "entry_price": p["entry_price"], "exit_date": date, "exit_price": fill,
        "shares": p["shares"], "pnl": round(pnl, 2),
        "return_pct": round(fill / p["entry_price"] - 1, 4),
        "days_held": p["days_held"], "exit_reason": reason,
        "conviction": p["conviction"], "thesis": p["thesis"],
    })


def process_bars(ledger: dict, bars: dict[str, pd.DataFrame], cfg_exits: dict | None,
                 kill_dd: float = 0.15) -> list[str]:
    """Advance the ledger through every bar after last_processed. Returns processed dates."""
    spy = bars["SPY"]
    dates = [d for d in spy.index if ledger["last_processed"] is None
             or d.strftime("%Y-%m-%d") > ledger["last_processed"]]
    if ledger["spy_start_close"] is None and len(spy):
        ledger["spy_start_close"] = float(spy["close"].iloc[-1])
    done = []
    for d in dates:
        ds = d.strftime("%Y-%m-%d")
        bar = {t: df.loc[d] for t, df in bars.items() if d in df.index}

        # 1. Fill pending orders decided before this bar, at its open.
        still = []
        for o in ledger["pending"]:
            if o["decided_on"] >= ds or o["ticker"] not in bar:
                still.append(o)
                continue
            px = float(bar[o["ticker"]]["open"])
            if o["side"] == "EXIT":
                if o["ticker"] in ledger["positions"]:
                    _close_position(ledger, o["ticker"], ds, px, "thesis_exit")
                continue
            fill = round(px * (1 + SLIPPAGE), 4)
            shares = int(o["dollars"] // fill)
            if shares < 1 or shares * fill > ledger["cash"] or ledger["kill_switch"]:
                ledger["decisions"].append({**o.get("log", {}), "date": ds,
                                            "status": "unfilled", "reason": "cash/kill/size"})
                continue
            stop = round(fill * (1 - o["stop_pct"]), 2)
            ledger["cash"] -= shares * fill
            ledger["positions"][o["ticker"]] = {
                "trade_id": ledger["next_trade_id"], "shares": shares, "entry_price": fill,
                "entry_date": ds, "stop_price": stop, "initial_stop": stop,
                "hold_days_target": o["hold_days"], "days_held": 0,
                "conviction": o["conviction"], "thesis": o["thesis"], "sector": o.get("sector"),
            }
            ledger["next_trade_id"] += 1
        ledger["pending"] = still

        # 2. Exits on this bar.
        for t in list(ledger["positions"]):
            if t not in bar:
                continue
            p, b = ledger["positions"][t], bar[t]
            if p["entry_date"] != ds:
                p["days_held"] += 1
            o_, lo, cl = float(b["open"]), float(b["low"]), float(b["close"])
            reason_for_stop = "breakeven_stop" if p["stop_price"] >= p["entry_price"] else "stop_loss"
            if p["entry_date"] != ds and o_ <= p["stop_price"]:
                _close_position(ledger, t, ds, o_, reason_for_stop)
                continue
            if lo <= p["stop_price"]:
                _close_position(ledger, t, ds, p["stop_price"], reason_for_stop)
                continue
            dec = evaluate_exit(direction="BUY", entry_price=p["entry_price"],
                                stop_price=p["stop_price"], price=cl, days_held=p["days_held"],
                                hold_days_target=p["hold_days_target"], cfg_exits=cfg_exits)
            if dec.exit_reason:
                _close_position(ledger, t, ds, cl, dec.exit_reason)
            elif dec.new_stop is not None and dec.new_stop > p["stop_price"]:
                p["stop_price"] = dec.new_stop

        # 3. Mark to market, benchmark, kill switch.
        closes = {t: float(b["close"]) for t, b in bar.items()}
        eq = equity_at(ledger, closes)
        ledger["peak_equity"] = max(ledger["peak_equity"], eq)
        if eq <= ledger["peak_equity"] * (1 - kill_dd):
            ledger["kill_switch"] = True
        spy_eq = ledger["start_capital"] * closes["SPY"] / ledger["spy_start_close"]
        invested = eq - ledger["cash"]
        ledger["equity"].append({
            "date": ds, "equity": round(eq, 2), "cash": round(ledger["cash"], 2),
            "invested": round(invested, 2), "spy_equity": round(spy_eq, 2),
            "open_positions": len(ledger["positions"]),
        })
        ledger["last_processed"] = ds
        done.append(ds)
    return done


def baseline_point(ledger: dict, as_of: str) -> None:
    """Record the starting equity row on the first run (before any trading)."""
    if not ledger["equity"]:
        ledger["equity"].append({"date": as_of, "equity": ledger["start_capital"],
                                 "cash": ledger["start_capital"], "invested": 0.0,
                                 "spy_equity": ledger["start_capital"], "open_positions": 0})


def is_finite(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))
