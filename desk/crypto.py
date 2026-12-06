"""
desk/crypto.py — Crypto paper desk: $100 virtual Binance spot account, long only.

Two books trade the same mechanical signal on 10 liquid USDT pairs:
    rules   Donchian breakout on closed 1h bars (enter above the prior 120-bar
            high, exit below the prior 24-bar low) — the edge_lab candidate.
    claude  The same signal, except new entries are skipped for coins Claude has
            blocked (daily review, 24h blocks with a written reason).
The gap between the two books measures whether Claude's judgment adds value.

Execution model (no lookahead): a signal on bar t's close fills at bar t+1's
open, +/- 0.05% slippage, 0.1% fee per side (Binance spot taker). Runs replay
every closed bar since the last run, so a sleeping PC loses nothing (up to the
~41 days one klines request returns).

    python -m desk.crypto run                 # hourly (Windows Task Scheduler)
    python -m desk.crypto status              # markdown snapshot for Claude's review
    python -m desk.crypto filter FILE.json    # apply Claude's blocks
    python -m desk.crypto export              # dashboard CSVs
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

DESK = Path(__file__).resolve().parent
STATE_PATH = DESK / "state" / "crypto.json"
OUT_DIR = DESK / "out"

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
           "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "LINKUSDT", "LTCUSDT"]
ENTRY_BARS, EXIT_BARS = 120, 24
FEE, SLIP = 0.001, 0.0005
CAPITAL, MAX_POSITIONS, MIN_NOTIONAL = 100.0, 5, 5.0
BOOKS = ("rules", "claude")
API = "https://api.binance.com/api/v3/klines"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(ts: pd.Timestamp | datetime) -> str:
    return pd.Timestamp(ts).tz_convert("UTC").strftime("%Y-%m-%dT%H:%MZ")


# ------------------------------------------------------------------ data

def fetch_klines(symbol: str, limit: int = 1000, retries: int = 3) -> pd.DataFrame:
    url = f"{API}?symbol={symbol}&interval=1h&limit={limit}"
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                raw = json.loads(r.read())
            break
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(3 * (attempt + 1))
    df = pd.DataFrame(raw, columns=["t", "open", "high", "low", "close", "volume", "close_time",
                                    "q", "n", "tb", "tq", "i"])
    df.index = pd.to_datetime(df["t"], unit="ms", utc=True)
    df["closed"] = df["close_time"] < int(_now().timestamp() * 1000)
    return df[["open", "high", "low", "close", "volume", "closed"]].astype(
        {"open": float, "high": float, "low": float, "close": float, "volume": float})


# ------------------------------------------------------------------ state

def _new_book() -> dict:
    return {"cash": CAPITAL, "positions": {}, "pending": [], "trades": [], "equity": []}


def load_state() -> dict | None:
    return json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else None


def save_state(s: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1))
    tmp.replace(STATE_PATH)


def _blocked(state: dict, symbol: str, ts: pd.Timestamp) -> str | None:
    for b in state.get("blocks", []):
        if b["symbol"] == symbol and pd.Timestamp(b["from"]) <= ts < pd.Timestamp(b["until"]):
            return b["reason"]
    return None


def _book_equity(book: dict, prices: dict[str, float]) -> float:
    return book["cash"] + sum(p["qty"] * prices.get(s, p["entry_price"]) for s, p in book["positions"].items())


# ------------------------------------------------------------------ engine

def process(state: dict, bars: dict[str, pd.DataFrame]) -> int:
    """Advance both books through every closed bar after state['last_bar']."""
    closed = {s: df[df["closed"]] for s, df in bars.items()}
    times = sorted(set().union(*[set(df.index) for df in closed.values()]))
    last = pd.Timestamp(state["last_bar"]) if state.get("last_bar") else None
    todo = [t for t in times if last is None or t > last]
    if last is not None and todo and todo[0] - last > pd.Timedelta(hours=1) and times[0] > last:
        state.setdefault("warnings", []).append(f"{_iso(_now())}: gap — klines start after last_bar {state['last_bar']}")

    # Channels from closed bars only: value at t uses bars strictly before t.
    hi = {s: df["high"].rolling(ENTRY_BARS).max().shift(1) for s, df in closed.items()}
    lo = {s: df["low"].rolling(EXIT_BARS).min().shift(1) for s, df in closed.items()}

    for t in todo:
        bar = {s: df.loc[t] for s, df in closed.items() if t in df.index}
        for name in BOOKS:
            book = state["books"][name]
            # 1. Fill orders decided on the previous bar, at this bar's open.
            still = []
            for o in book["pending"]:
                s = o["symbol"]
                if s not in bar or pd.Timestamp(o["decided_at"]) >= t:
                    still.append(o)
                    continue
                op = float(bar[s]["open"])
                if o["side"] == "SELL" and s in book["positions"]:
                    p = book["positions"].pop(s)
                    fill = op * (1 - SLIP)
                    proceeds = p["qty"] * fill * (1 - FEE)
                    book["cash"] += proceeds
                    book["trades"].append({
                        "symbol": s, "entry_time": p["entry_time"], "exit_time": _iso(t),
                        "entry_price": round(p["entry_price"], 6), "exit_price": round(fill, 6),
                        "cost": round(p["cost"], 4), "proceeds": round(proceeds, 4),
                        "pnl": round(proceeds - p["cost"], 4),
                        "return_pct": round(proceeds / p["cost"] - 1, 4),
                        "hours_held": int((t - pd.Timestamp(p["entry_time"])) / pd.Timedelta(hours=1)),
                    })
                elif o["side"] == "BUY" and s not in book["positions"]:
                    dollars = min(o["dollars"], book["cash"])
                    if dollars >= MIN_NOTIONAL:
                        fill = op * (1 + SLIP)
                        book["positions"][s] = {"qty": dollars * (1 - FEE) / fill, "entry_price": fill,
                                                "entry_time": _iso(t), "cost": dollars}
                        book["cash"] -= dollars
            book["pending"] = still

            # 2. Signals on this bar's close → orders for the next open.
            prices = {s: float(b["close"]) for s, b in bar.items()}
            eq = _book_equity(book, prices)
            pending_syms = {o["symbol"] for o in book["pending"]}
            for s, b in bar.items():
                h, l_ = hi[s].get(t), lo[s].get(t)
                if pd.isna(h) or pd.isna(l_) or s in pending_syms:
                    continue
                c = float(b["close"])
                if s in book["positions"] and c < l_:
                    book["pending"].append({"side": "SELL", "symbol": s, "decided_at": _iso(t)})
                elif s not in book["positions"] and c > h:
                    if len(book["positions"]) + sum(o["side"] == "BUY" for o in book["pending"]) >= MAX_POSITIONS:
                        continue
                    if name == "claude":
                        why = _blocked(state, s, t)
                        if why:
                            state.setdefault("skipped", []).append(
                                {"time": _iso(t), "symbol": s, "reason": why})
                            continue
                    book["pending"].append({"side": "BUY", "symbol": s, "decided_at": _iso(t),
                                            "dollars": round(eq / MAX_POSITIONS, 4)})
            # 3. Mark to market.
            book["equity"].append({"time": _iso(t), "equity": round(eq, 4)})
        state["last_bar"] = _iso(t)
        if "BTCUSDT" in bar:
            state["btc_last"] = float(bar["BTCUSDT"]["close"])
    return len(todo)


def run() -> str:
    bars = {s: fetch_klines(s) for s in SYMBOLS}
    state = load_state()
    if state is None:
        start = max(df[df["closed"]].index[-1] for df in bars.values())
        state = {"created_at": _iso(_now()), "start_bar": _iso(start), "last_bar": _iso(start),
                 "btc_start": float(bars["BTCUSDT"].loc[start, "close"]), "blocks": [], "skipped": [],
                 "books": {b: _new_book() for b in BOOKS}}
        for b in BOOKS:
            state["books"][b]["equity"].append({"time": _iso(start), "equity": CAPITAL})
    n = process(state, bars)
    state["last_run"] = _iso(_now())
    save_state(state)
    return f"{_iso(_now())} processed {n} bar(s); last_bar {state['last_bar']}"


# ------------------------------------------------------------------ Claude's review

def status() -> str:
    state = load_state()
    if state is None:
        return "no crypto state yet — run first"
    bars = {s: fetch_klines(s, limit=200) for s in SYMBOLS}
    lines = [f"# Crypto desk — last bar {state['last_bar']} (run {state.get('last_run')})", ""]
    for name in BOOKS:
        bk = state["books"][name]
        prices = {s: float(df["close"].iloc[-1]) for s, df in bars.items()}
        eq = _book_equity(bk, prices)
        lines.append(f"**{name}**: equity ${eq:.2f} ({eq / CAPITAL - 1:+.1%}), cash ${bk['cash']:.2f}, "
                     f"positions {sorted(bk['positions'])}, pending {[o['symbol'] + ':' + o['side'] for o in bk['pending']]}, "
                     f"closed trades {len(bk['trades'])}")
    btc = float(bars["BTCUSDT"]["close"].iloc[-1])
    lines += [f"BTC buy&hold: ${CAPITAL * btc / state['btc_start']:.2f}", "",
              "| Coin | Price | 24h | 7d | to 120h high (entry) | to 24h low (exit) | Rules pos |",
              "|---|---|---|---|---|---|---|"]
    for s, df in bars.items():
        c = df[df["closed"]]
        last = float(c["close"].iloc[-1])
        h = float(c["high"].iloc[-ENTRY_BARS:].max())
        l_ = float(c["low"].iloc[-EXIT_BARS:].min())
        r24 = last / float(c["close"].iloc[-25]) - 1
        r7 = last / float(c["close"].iloc[-169]) - 1 if len(c) > 169 else float("nan")
        pos = "LONG" if s in state["books"]["rules"]["positions"] else ""
        lines.append(f"| {s} | {last:g} | {r24:+.1%} | {r7:+.1%} | {h / last - 1:+.1%} | {l_ / last - 1:+.1%} | {pos} |")
    active = [b for b in state.get("blocks", []) if pd.Timestamp(b["until"]) > pd.Timestamp(_now())]
    lines += ["", f"Active Claude blocks: {[(b['symbol'], b['until'], b['reason']) for b in active] or 'none'}"]
    sk = state.get("skipped", [])[-5:]
    if sk:
        lines.append(f"Recently skipped by blocks: {sk}")
    if state.get("warnings"):
        lines.append(f"Warnings: {state['warnings'][-3:]}")
    return "\n".join(lines)


def apply_filter(path: str) -> str:
    """FILE: {"notes": str, "blocks": [{"symbol": "SOLUSDT", "hours": 24, "reason": "..."}]}"""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    state = load_state()
    now = _now().replace(minute=0, second=0, microsecond=0)
    added = []
    for b in spec.get("blocks", []):
        if b["symbol"] not in SYMBOLS:
            continue
        hours = int(min(max(int(b.get("hours", 24)), 1), 72))
        state["blocks"].append({"symbol": b["symbol"], "from": _iso(now),
                                "until": _iso(now + timedelta(hours=hours)), "reason": b["reason"]})
        added.append(f"{b['symbol']} {hours}h")
    state.setdefault("reviews", []).append({"time": _iso(_now()), "notes": spec.get("notes", ""),
                                            "blocks": added})
    save_state(state)
    return f"blocks added: {added or 'none'}"


# ------------------------------------------------------------------ export

def export() -> list[Path]:
    state = load_state()
    OUT_DIR.mkdir(exist_ok=True)
    r_eq = {e["time"]: e["equity"] for e in state["books"]["rules"]["equity"]}
    c_eq = {e["time"]: e["equity"] for e in state["books"]["claude"]["equity"]}
    times = sorted(r_eq)
    # 4-hourly points plus the latest, to keep the file small.
    keep = [t for t in times if t.endswith(("00:00Z", "04:00Z", "08:00Z", "12:00Z", "16:00Z", "20:00Z"))]
    if times and (not keep or keep[-1] != times[-1]):
        keep.append(times[-1])
    if times and times[0] not in keep:
        keep.insert(0, times[0])
    btc_curve = _btc_curve(state, keep)
    eq_rows = [{"time": t, "rules_equity": r_eq.get(t), "claude_equity": c_eq.get(t),
                "btc_equity": btc_curve.get(t)} for t in keep]

    trade_rows = []
    for name in BOOKS:
        for tr in state["books"][name]["trades"]:
            trade_rows.append({"book": name, **tr})
    trade_rows.sort(key=lambda r: r["exit_time"], reverse=True)
    pos_rows = [{"book": name, "symbol": s, **p} for name in BOOKS
                for s, p in state["books"][name]["positions"].items()]
    block_rows = [{"from": b["from"], "until": b["until"], "symbol": b["symbol"], "reason": b["reason"]}
                  for b in reversed(state.get("blocks", []))][:60]

    files = {
        "crypto_equity.csv": (eq_rows, ["time", "rules_equity", "claude_equity", "btc_equity"]),
        "crypto_trades.csv": (trade_rows[:200], ["book", "symbol", "entry_time", "exit_time", "entry_price",
                                                 "exit_price", "cost", "pnl", "return_pct", "hours_held"]),
        "crypto_positions.csv": (pos_rows, ["book", "symbol", "entry_time", "entry_price", "cost", "qty"]),
        "crypto_blocks.csv": (block_rows, ["from", "until", "symbol", "reason"]),
    }
    out = []
    for fname, (rows, cols) in files.items():
        p = OUT_DIR / fname
        with p.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        out.append(p)
    return out


def _btc_curve(state: dict, times: list[str]) -> dict[str, float]:
    """BTC buy & hold at the kept times (from the run's own klines cache)."""
    cache = DESK / "state" / "crypto_btc_closes.json"
    closes = json.loads(cache.read_text()) if cache.exists() else {}
    try:
        df = fetch_klines("BTCUSDT")
        for ts, c in df[df["closed"]]["close"].items():
            closes[_iso(ts)] = float(c)
        cache.write_text(json.dumps(closes))
    except Exception:
        pass
    return {t: round(CAPITAL * closes[t] / state["btc_start"], 4) for t in times if t in closes}


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("status")
    f = sub.add_parser("filter")
    f.add_argument("file")
    sub.add_parser("export")
    a = ap.parse_args()
    if a.cmd == "run":
        msg = run()
        print(msg)
        with (DESK / "state" / "crypto_run.log").open("a", encoding="utf-8") as fh:
            fh.write(msg + "\n")
    elif a.cmd == "status":
        print(status())
    elif a.cmd == "filter":
        print(apply_filter(a.file))
    elif a.cmd == "export":
        for p in export():
            print(p)
