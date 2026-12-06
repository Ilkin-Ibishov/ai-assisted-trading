"""
desk/session.py — The three steps of a Claude paper-desk session.

    python -m desk.session prepare            # advance ledger, write today's snapshot
    python -m desk.session decide FILE.json    # apply Claude's decisions (vetoes, risk, sizing)
    python -m desk.session export             # write dashboard CSVs to desk/out/

See desk/PLAYBOOK.md for the full session procedure.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from pathlib import Path

import pandas as pd

from config.loader import load_config
from desk import ledger as L
from desk.market import fetch_bars, indicators, regime, sector_of, atr
from risk.risk_manager import position_pct
from risk.vetoes import check_vetoes

log = logging.getLogger(__name__)
OUT_DIR = Path(__file__).resolve().parent / "out"
SNAP_PATH = L.STATE_DIR / "snapshot.json"


def _universe(cfg: dict) -> list[str]:
    return list(cfg["universe"]["tickers"])


# ---------------------------------------------------------------- signal scoring

ANALYSTS = ("news", "technical", "fundamentals")


def score_signals(led: dict, bars: dict[str, pd.DataFrame]) -> int:
    """Attach realised 1- and 5-day returns (and SPY's) to past decisions.

    Reference price is the decision date's close (the as-of bar the signals saw).
    Returns how many decisions got a new score.
    """
    spy = bars.get("SPY")
    n = 0
    for d in led["decisions"]:
        if d.get("ret_5d") is not None:
            continue
        df = bars.get(d["ticker"])
        if df is None:
            continue
        try:
            i = df.index.get_loc(pd.Timestamp(d["date"]))
        except KeyError:
            continue
        c0 = float(df["close"].iloc[i])
        changed = False
        for h in (1, 5):
            key = f"ret_{h}d"
            if d.get(key) is None and i + h < len(df):
                d[key] = round(float(df["close"].iloc[i + h]) / c0 - 1, 5)
                changed = True
                if spy is not None and pd.Timestamp(d["date"]) in spy.index:
                    j = spy.index.get_loc(pd.Timestamp(d["date"]))
                    if j + h < len(spy):
                        d[f"spy_ret_{h}d"] = round(float(spy["close"].iloc[j + h]) / float(spy["close"].iloc[j]) - 1, 5)
        n += changed
    return n


def signal_rows(led: dict) -> list[dict]:
    """One row per non-zero analyst signal, with its realised outcome."""
    rows = []
    for d in led["decisions"]:
        for a in ANALYSTS:
            sig = (d.get("analysts") or {}).get(a) or {}
            try:
                s = int(sig.get("signal", 0))
            except (TypeError, ValueError):
                continue
            if s == 0:
                continue
            r1, r5, spy5 = d.get("ret_1d"), d.get("ret_5d"), d.get("spy_ret_5d")
            ex5 = None if r5 is None or spy5 is None else round(r5 - spy5, 5)
            hit = lambda r: None if r is None or r == 0 else int((r > 0) == (s > 0))
            rows.append({"date": d["date"], "ticker": d["ticker"], "analyst": a, "signal": s,
                         "confidence": sig.get("confidence"), "ret_1d": r1, "ret_5d": r5,
                         "excess_5d": ex5, "hit_1d": hit(r1), "hit_5d": hit(r5), "hit_5d_excess": hit(ex5)})
    return rows


# ---------------------------------------------------------------- prepare

def prepare(bars: dict[str, pd.DataFrame] | None = None) -> dict:
    cfg = load_config()
    tickers = _universe(cfg)
    if bars is None:
        bars = fetch_bars(tickers + ["SPY", "^VIX"])
    spy = bars["SPY"]
    as_of = spy.index[-1].strftime("%Y-%m-%d")

    led = L.load()
    if led is None:
        led = L.new_ledger(start_date=as_of)
        led["last_processed"] = as_of
        led["spy_start_close"] = float(spy["close"].iloc[-1])
        L.baseline_point(led, as_of)
        processed = []
    else:
        processed = L.process_bars(led, bars, cfg.get("exits"),
                                   kill_dd=cfg["risk"]["kill_switch_drawdown"])
    shadow = led.get("shadow")
    if shadow is None:
        shadow = L.new_ledger(start_date=led["start_date"], capital=led["start_capital"])
        shadow.update(last_processed=led["last_processed"], spy_start_close=led["spy_start_close"])
        L.baseline_point(shadow, led["last_processed"])
        led["shadow"] = shadow
    else:
        L.process_bars(shadow, bars, cfg.get("exits"), kill_dd=1.0)   # no kill switch
    score_signals(led, bars)
    L.save(led)

    rows = {}
    for t in tickers:
        df = bars.get(t)
        if df is None or len(df) < 60:
            continue
        ind = indicators(df)
        ind["held"] = t in led["positions"]
        ind["pending"] = any(o["ticker"] == t for o in led["pending"])
        rows[t] = ind

    closes = {t: float(df["close"].iloc[-1]) for t, df in bars.items()}
    eq = L.equity_at(led, closes)
    invested = eq - led["cash"]
    pending_dollars = sum(o.get("dollars", 0) for o in led["pending"] if o["side"] == "BUY")
    snap = {
        "as_of": as_of,
        "processed_dates": processed,
        "regime": regime(spy, bars.get("^VIX")),
        "spy": indicators(spy),
        "vix": round(float(bars["^VIX"]["close"].iloc[-1]), 2) if "^VIX" in bars else None,
        "account": {
            "equity": round(eq, 2), "cash": round(led["cash"], 2),
            "exposure": round((invested + pending_dollars) / eq, 3),
            "max_exposure": cfg["risk"]["max_portfolio_exposure"],
            "kill_switch": led["kill_switch"],
            "drawdown_from_peak": round(eq / led["peak_equity"] - 1, 4),
        },
        "positions": {t: {**p, "last_close": closes.get(t),
                          "unrealized_pct": round(closes.get(t, p["entry_price"]) / p["entry_price"] - 1, 4)}
                      for t, p in led["positions"].items()},
        "pending": led["pending"],
        "tickers": rows,
        "recent_trades": led["trades"][-10:],
    }
    SNAP_PATH.write_text(json.dumps(snap, indent=1, default=str))
    return snap


def snapshot_markdown(snap: dict) -> str:
    a = snap["account"]
    lines = [f"# Desk snapshot — as of {snap['as_of']} (close)",
             f"Regime **{snap['regime']}** | SPY {snap['spy']['close']} (20d {snap['spy']['ret_20d']:+.1%}) "
             f"| VIX {snap['vix']}",
             f"Equity ${a['equity']:,.2f} | cash ${a['cash']:,.2f} | exposure {a['exposure']:.0%} "
             f"of {a['max_exposure']:.0%} | DD {a['drawdown_from_peak']:+.1%} | kill switch {a['kill_switch']}",
             f"Processed bars: {', '.join(snap['processed_dates']) or 'none (first run)'}", "",
             "| Ticker | Close | 1d | 5d | 20d | 60d | vs SMA50 | vs SMA200 | RSI | MACD h | ATR% | 52wH | Vol× | Held |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]

    def pct(x):
        return "—" if x is None else f"{x:+.1%}"

    for t, r in snap["tickers"].items():
        v50 = (r["close"] / r["sma50"] - 1) if r["sma50"] else None
        v200 = (r["close"] / r["sma200"] - 1) if r["sma200"] else None
        lines.append(f"| {t} | {r['close']} | {pct(r['ret_1d'])} | {pct(r['ret_5d'])} | {pct(r['ret_20d'])} | "
                     f"{pct(r['ret_60d'])} | {pct(v50)} | {pct(v200)} | {r['rsi14']} | {r['macd_hist']} | "
                     f"{r['atr_pct']:.1%} | {pct(r['from_52w_high'])} | {r['vol_ratio20']} | "
                     f"{'HELD' if r['held'] else ('PEND' if r['pending'] else '')} |")
    if snap["positions"]:
        lines += ["", "## Open positions"]
        for t, p in snap["positions"].items():
            lines.append(f"- {t}: {p['shares']} @ {p['entry_price']} since {p['entry_date']}, "
                         f"stop {p['stop_price']}, {p['days_held']}/{p['hold_days_target']}d, "
                         f"P&L {p['unrealized_pct']:+.1%} — {p['thesis']}")
    if snap["recent_trades"]:
        lines += ["", "## Recent closed trades"]
        for tr in snap["recent_trades"]:
            lines.append(f"- {tr['ticker']} {tr['entry_date']}→{tr['exit_date']} {tr['return_pct']:+.1%} "
                         f"({tr['exit_reason']})")
    return "\n".join(lines)


# ---------------------------------------------------------------- decide

def _stop_pct(df: pd.DataFrame, risk: dict) -> float:
    a = float(atr(df).iloc[-1])
    last = float(df["close"].iloc[-1])
    pct = risk.get("atr_stop_multiplier", 2.5) * a / last
    return round(min(max(pct, risk.get("atr_stop_min_pct", 0.03)), risk.get("atr_stop_max_pct", 0.10)), 4)


def _book_state(book: dict, closes: dict[str, float]) -> dict:
    eq = L.equity_at(book, closes)
    pend = sum(o.get("dollars", 0) for o in book["pending"] if o["side"] == "BUY")
    return {"equity": eq, "exposure": (eq - book["cash"]) + pend,
            "sectors": {p.get("sector") for p in book["positions"].values()}
                       | {o.get("sector") for o in book["pending"] if o["side"] == "BUY"}}


def _buy_block_reason(book: dict, t: str, conv: int, sector, state: dict, risk: dict) -> str | None:
    if t in book["positions"] or any(o["ticker"] == t for o in book["pending"]):
        return "already held or pending"
    if conv < risk["min_conviction_to_trade"]:
        return f"conviction {conv} < {risk['min_conviction_to_trade']}"
    if sector and sector in state["sectors"] and risk.get("max_positions_per_sector"):
        return f"sector limit: already hold {sector}"
    dollars = state["equity"] * min(position_pct(conv), risk["max_position_pct"])
    if state["exposure"] + dollars > risk["max_portfolio_exposure"] * state["equity"]:
        return f"exposure cap {risk['max_portfolio_exposure']:.0%}"
    return None


def _order(t, as_of, dollars, stop_pct, hold, conv, d, sector) -> dict:
    return {"side": "BUY", "ticker": t, "decided_on": as_of, "dollars": dollars,
            "stop_pct": stop_pct, "hold_days": hold, "conviction": conv,
            "thesis": d.get("thesis", ""), "sector": sector}


def decide(decisions: dict, bars: dict[str, pd.DataFrame] | None = None) -> list[dict]:
    cfg = load_config()
    risk = cfg["risk"]
    led = L.load()
    snap = json.loads(SNAP_PATH.read_text())
    if led is None:
        raise SystemExit("No ledger — run prepare first")
    if decisions.get("as_of") != snap["as_of"] or snap["as_of"] != led["last_processed"]:
        raise SystemExit(f"Stale decisions: file as_of={decisions.get('as_of')}, "
                         f"snapshot={snap['as_of']}, ledger={led['last_processed']}")
    if bars is None:
        bars = fetch_bars(_universe(cfg) + ["SPY"], period="1y")

    eq = snap["account"]["equity"]
    closes = {t: float(df["close"].iloc[-1]) for t, df in bars.items()}
    shadow = led["shadow"]
    main_state = _book_state(led, closes)
    sh_state = _book_state(shadow, closes)
    results = []

    for d in decisions["decisions"]:
        t, action = d["ticker"], d["action"].upper()
        conv = int(d.get("conviction", 0))
        entry = {"date": snap["as_of"], "ticker": t, "action": action, "conviction": conv,
                 "thesis": d.get("thesis", ""), "bull_case": d.get("bull_case", ""),
                 "bear_case": d.get("bear_case", ""), "sources": d.get("sources", []),
                 "analysts": d.get("analysts", {})}

        def finish(status, reason="", **extra):
            entry.update(status=status, reason=reason, **extra)
            led["decisions"].append(entry)
            results.append(entry)

        if action == "HOLD":
            finish("noted")
            continue
        if action == "EXIT":
            if t not in led["positions"]:
                finish("rejected", "not held")
            else:
                led["pending"].append({"side": "EXIT", "ticker": t, "decided_on": snap["as_of"]})
                finish("approved", "exit at next open")
            if t in led["shadow"]["positions"]:
                led["shadow"]["pending"].append({"side": "EXIT", "ticker": t, "decided_on": snap["as_of"]})
            continue
        if action != "BUY":
            finish("rejected", "long_only: only BUY / EXIT / HOLD")
            continue
        df = bars.get(t)
        if df is None or len(df) < 30:
            finish("rejected", "no price data")
            continue
        rows = df.tail(20).reset_index(drop=True).to_dict("records")
        vetoes = check_vetoes("BUY", analyst_outputs=d.get("analysts", {}), regime=snap["regime"],
                              ohlcv_rows=rows, cfg_vetoes=cfg.get("vetoes"))
        sector = sector_of(t)
        stop_pct = _stop_pct(df, risk)
        hold = int(min(max(int(d.get("hold_days", 5)), 3), 10))

        # Shadow ("no vetoes") book: same rules except vetoes and kill switch.
        sh_reason = _buy_block_reason(shadow, t, conv, sector, sh_state, risk)
        if sh_reason is None:
            sh_dollars = round(sh_state["equity"] * min(position_pct(conv), risk["max_position_pct"]), 2)
            shadow["pending"].append(_order(t, snap["as_of"], sh_dollars, stop_pct, hold, conv, d, sector))
            sh_state["exposure"] += sh_dollars
            sh_state["sectors"].add(sector)
        entry["shadow"] = "entered" if sh_reason is None else f"skipped: {sh_reason}"

        if led["kill_switch"]:
            finish("rejected", "kill switch active")
            continue
        reason = _buy_block_reason(led, t, conv, sector, main_state, risk)
        if reason:
            finish("rejected", reason)
            continue
        if vetoes:
            finish("vetoed", "; ".join(v.detail for v in vetoes), vetoes=[v.code for v in vetoes])
            continue
        pct = min(position_pct(conv), risk["max_position_pct"])
        dollars = round(eq * pct, 2)
        led["pending"].append(_order(t, snap["as_of"], dollars, stop_pct, hold, conv, d, sector))
        main_state["exposure"] += dollars
        main_state["sectors"].add(sector)
        finish("approved", f"${dollars:,.0f} ({pct:.0%}) at next open, stop -{stop_pct:.1%}, hold {hold}d",
               dollars=dollars, stop_pct=stop_pct, hold_days=hold)

    led.setdefault("sessions", []).append({"as_of": snap["as_of"], "at": L._now(),
                                           "notes": decisions.get("session_notes", ""),
                                           "n_decisions": len(results)})
    L.save(led)
    return results


# ---------------------------------------------------------------- export

def _write_csv(path: Path, rows: list[dict], cols: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                        for k, v in r.items()})


def export() -> list[Path]:
    led = L.load()
    snap = json.loads(SNAP_PATH.read_text())
    OUT_DIR.mkdir(exist_ok=True)
    pos_rows = [{"ticker": t, **p} for t, p in snap["positions"].items()]
    shadow = led.get("shadow") or L.new_ledger(led["start_date"])
    sh_eq = {r["date"]: r["equity"] for r in shadow["equity"]}
    eq_rows = [{**r, "no_veto_equity": sh_eq.get(r["date"])} for r in led["equity"]]
    files = {
        "equity.csv": (eq_rows, ["date", "equity", "no_veto_equity", "spy_equity", "cash", "invested",
                                 "open_positions"]),
        "positions.csv": (pos_rows, ["ticker", "shares", "entry_date", "entry_price", "last_close",
                                     "unrealized_pct", "stop_price", "days_held", "hold_days_target",
                                     "conviction", "sector", "thesis"]),
        "trades.csv": (led["trades"], ["trade_id", "ticker", "entry_date", "exit_date", "entry_price",
                                       "exit_price", "shares", "pnl", "return_pct", "days_held",
                                       "exit_reason", "conviction", "thesis"]),
        "decisions.csv": (list(reversed(led["decisions"]))[:60], ["date", "ticker", "action", "conviction",
                                                             "status", "reason", "shadow", "thesis",
                                                             "bear_case", "sources"]),
        "signals.csv": (signal_rows(led), ["date", "ticker", "analyst", "signal", "confidence", "ret_1d",
                                           "ret_5d", "excess_5d", "hit_1d", "hit_5d", "hit_5d_excess"]),
        "no_veto_trades.csv": (shadow["trades"], ["trade_id", "ticker", "entry_date", "exit_date",
                                                  "entry_price", "exit_price", "shares", "pnl",
                                                  "return_pct", "days_held", "exit_reason"]),
        "pending.csv": (led["pending"], ["side", "ticker", "decided_on", "dollars", "stop_pct",
                                         "hold_days", "conviction", "thesis"]),
    }
    paths = []
    for name, (rows, cols) in files.items():
        p = OUT_DIR / name
        _write_csv(p, rows, cols)
        paths.append(p)
    return paths


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prepare")
    pd_ = sub.add_parser("decide")
    pd_.add_argument("file")
    sub.add_parser("export")
    sub.add_parser("show")
    args = ap.parse_args()

    if args.cmd == "prepare":
        print(snapshot_markdown(prepare()))
    elif args.cmd == "show":
        print(snapshot_markdown(json.loads(SNAP_PATH.read_text())))
    elif args.cmd == "decide":
        for r in decide(json.loads(Path(args.file).read_text(encoding="utf-8"))):
            print(f"{r['ticker']:6} {r['action']:5} conv={r['conviction']:>2} {r['status']:9} {r['reason']}")
    elif args.cmd == "export":
        for p in export():
            print(p)
