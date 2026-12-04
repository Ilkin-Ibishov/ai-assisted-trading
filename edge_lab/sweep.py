"""
edge_lab/sweep.py — Walk-forward sweep of all hypotheses, scored against the gate.

Protocol (pre-registered):
    TRAIN  2020-01-01 .. 2023-12-31   pick ONE param set per strategy, by mean
                                      train Sharpe across all symbols (not per
                                      symbol — per-symbol picking overfits)
    TEST   2024-01-01 .. end          report only the chosen params, untouched
    Robustness: share of the whole grid with positive OOS Sharpe. A real edge is
    a region of parameter space, not one lucky point.

Usage:
    python -m edge_lab.sweep --symbols BTCUSDT,ETHUSDT,SOLUSDT
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from edge_lab import engine
from edge_lab.data import load
from edge_lab.strategies import REGISTRY

log = logging.getLogger(__name__)

TRAIN = ("2020-01-01", "2023-12-31")
TEST_START = "2024-01-01"
OUT_DIR = Path(__file__).resolve().parent / "results"


def _slice(df: pd.DataFrame, start: str, end: str | None = None) -> pd.DataFrame:
    return df.loc[start:end] if end else df.loc[start:]


def evaluate(symbols: list[str], strategies: list[str], costs: engine.Costs) -> dict:
    bars_cache: dict[tuple[str, str], pd.DataFrame] = {}

    def bars(sym: str, tf: str) -> pd.DataFrame:
        key = (sym, tf)
        if key not in bars_cache:
            bars_cache[key] = load(sym, "5m", resample=None if tf == "5m" else tf)
        return bars_cache[key]

    report: dict = {"protocol": {"train": TRAIN, "test_start": TEST_START,
                                 "costs": costs.__dict__, "gate": engine.GATE},
                    "strategies": {}}

    for name in strategies:
        fn, tf, grid = REGISTRY[name]
        rows = []
        for params in grid:
            per_sym = {}
            for sym in symbols:
                b = bars(sym, tf)
                res = engine.run(b, fn(b, **params), costs)   # causal: compute on full history
                per_sym[sym] = {
                    "train": engine.metrics(_slice(res, *TRAIN)),
                    "test_res": _slice(res, TEST_START),
                }
            train_sharpe = np.mean([v["train"].get("sharpe", 0) for v in per_sym.values()])
            train_trades = sum(v["train"].get("trades", 0) for v in per_sym.values())
            test_sharpes = [engine.metrics(v["test_res"]).get("sharpe", 0) for v in per_sym.values()]
            rows.append((params, train_sharpe, train_trades, per_sym, float(np.mean(test_sharpes))))
            log.info("%s %s train_sharpe=%.2f test_sharpe=%.2f", name, params, train_sharpe, np.mean(test_sharpes))

        eligible = [r for r in rows if r[2] >= 100] or rows
        best = max(eligible, key=lambda r: r[1])
        params, train_sharpe, _, per_sym, _ = best

        # Equal-weight portfolio across symbols, out of sample.
        test_frames = [v["test_res"] for v in per_sym.values()]
        port = sum(f[["gross", "cost", "net"]] for f in test_frames) / len(test_frames)
        port["pos"] = sum(np.sign(f["pos"]) for f in test_frames)  # for exposure only
        port_m = engine.metrics(port)
        port_m["trades"] = sum(engine.metrics(f)["trades"] for f in test_frames)
        port_m["profit_factor"] = _pooled_pf(test_frames)

        report["strategies"][name] = {
            "timeframe": tf,
            "chosen_params": params,
            "train_sharpe_mean": round(train_sharpe, 2),
            "test_per_symbol": {s: engine.metrics(v["test_res"]) for s, v in per_sym.items()},
            "test_portfolio": port_m,
            "passes_gate": engine.passes_gate(port_m),
            "grid_size": len(rows),
            "grid_share_positive_oos": round(np.mean([r[4] > 0 for r in rows]), 2),
        }
    return report


def _pooled_pf(frames: list[pd.DataFrame]) -> float:
    t = pd.concat([engine.trades(f) for f in frames])
    gains, losses = t[t > 0].sum(), -t[t <= 0].sum()
    return round(gains / losses, 2) if losses > 0 else float("inf")


def to_markdown(report: dict) -> str:
    lines = ["# edge_lab sweep — out-of-sample results",
             f"Train {report['protocol']['train'][0]}..{report['protocol']['train'][1]}, "
             f"test {report['protocol']['test_start']}..end. Costs: {report['protocol']['costs']}. "
             f"Gate: {report['protocol']['gate']}", "",
             "| Strategy | TF | Params | OOS trades | /wk | PF | Win | Sharpe | CAGR | MaxDD | Grid +OOS | Gate |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in report["strategies"].items():
        m = s["test_portfolio"]
        lines.append(
            f"| {name} | {s['timeframe']} | {s['chosen_params']} | {m['trades']} | "
            f"{m['trades_per_week']} | {m['profit_factor']} | {m['win_rate']} | {m['sharpe']} | "
            f"{m['cagr']} | {m['max_dd']} | {s['grid_share_positive_oos']} | "
            f"{'PASS' if s['passes_gate'] else 'fail'} |")
    lines += ["", "## Per symbol (OOS)", ""]
    for name, s in report["strategies"].items():
        for sym, m in s["test_per_symbol"].items():
            lines.append(f"- {name} {sym}: trades {m['trades']}, PF {m['profit_factor']}, "
                         f"Sharpe {m['sharpe']}, CAGR {m['cagr']}, MaxDD {m['max_dd']}, "
                         f"cost share {m['cost_share']}")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--strategies", default=",".join(REGISTRY))
    ap.add_argument("--fee", type=float, default=engine.Costs.fee)
    ap.add_argument("--slippage", type=float, default=engine.Costs.slippage)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    rep = evaluate(args.symbols.split(","), args.strategies.split(","),
                   engine.Costs(fee=args.fee, slippage=args.slippage))
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "sweep.json").write_text(json.dumps(rep, indent=2, default=str))
    md = to_markdown(rep)
    (OUT_DIR / "sweep.md").write_text(md, encoding="utf-8")
    print(md)
