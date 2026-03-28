from __future__ import annotations

"""
baseline_eval.py — Evaluate baseline vs LLM technical signals against 5-day returns.

Usage:
    python evaluation/baseline_eval.py --split validate
"""

import argparse
import json
import logging
import math
import os
import random
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Literal

import pandas as pd

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backtest.backtester import get_date_range
from config.loader import load_config
from pipeline.pipeline import load_ohlcv, _filter_ohlcv_before
from agents.technical_analyst import TechnicalAnalyst


log = logging.getLogger(__name__)

Decision = Literal["BUY", "SELL", "HOLD"]


def _get_db_path(cfg: dict) -> Path:
    env = os.environ.get("DB_PATH")
    if env:
        return Path(env)
    return Path(cfg["logging"]["db_path"])


def _iter_technical_signals(
    db_path: Path,
    start_date: str,
    end_date: str,
) -> Iterable[tuple[str, str, int]]:
    """Yield (ticker, trade_date, signal_int) rows for the technical agent."""
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            """
            SELECT ticker, trade_date, signal
            FROM agent_signals
            WHERE agent = 'technical'
              AND trade_date BETWEEN ? AND ?
            ORDER BY trade_date, ticker
            """,
            (start_date, end_date),
        )
        for ticker, trade_date, signal in cur:
            yield str(ticker), str(trade_date), int(signal)
    finally:
        conn.close()


def _map_signal_to_decision(signal: int) -> Decision:
    if signal > 0:
        return "BUY"
    if signal < 0:
        return "SELL"
    return "HOLD"


def _compute_forward_return(
    df: pd.DataFrame,
    trade_date: str,
    horizon_days: int = 5,
) -> float | None:
    """Compute 5-business-day forward return based on close prices.

    We locate the last bar strictly before *trade_date* (same lookahead rule as
    the pipeline), then look horizon_days bars ahead.
    """
    if df is None or df.empty:
        return None

    df_past = _filter_ohlcv_before(df, trade_date)
    if df_past.empty:
        return None

    last_idx = df_past.index[-1]
    all_index = df.index
    try:
        pos = all_index.get_loc(last_idx)
    except KeyError:
        return None

    forward_pos = pos + horizon_days
    if forward_pos >= len(all_index):
        return None

    entry_close = float(df.loc[last_idx, "close"])
    forward_close = float(df.iloc[forward_pos]["close"])
    if entry_close <= 0 or math.isnan(entry_close) or math.isnan(forward_close):
        return None

    return (forward_close - entry_close) / entry_close


def _ground_truth_label(forward_ret: float) -> int:
    if forward_ret > 0:
        return 1
    if forward_ret < 0:
        return -1
    return 0


def _decision_correct(decision: Decision, gt: int) -> bool:
    if decision == "HOLD":
        return True
    if decision == "BUY":
        return gt > 0
    if decision == "SELL":
        return gt < 0
    return False


def _build_confusion_and_metrics(
    decisions: list[Decision],
    gts: list[int],
) -> dict:
    assert len(decisions) == len(gts)
    confusion: dict[tuple[Decision, int], int] = defaultdict(int)
    total = len(decisions)
    correct = 0

    for d, gt in zip(decisions, gts):
        confusion[(d, gt)] += 1
        if _decision_correct(d, gt):
            correct += 1

    def _per_signal(decision: Decision) -> dict:
        tp = sum(1 for d, gt in zip(decisions, gts) if d == decision and _decision_correct(d, gt))
        fp = sum(1 for d, gt in zip(decisions, gts) if d == decision and not _decision_correct(d, gt))
        fn = sum(
            1
            for d, gt in zip(decisions, gts)
            if d != decision and (
                (decision == "BUY" and gt > 0)
                or (decision == "SELL" and gt < 0)
            )
        )
        precision = tp / (tp + fp) if tp + fp > 0 else 0.0
        recall = tp / (tp + fn) if tp + fn > 0 else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall > 0 else 0.0
        support = sum(1 for d in decisions if d == decision)
        return {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
        }

    return {
        "samples": total,
        "accuracy": round(correct / total, 4) if total > 0 else 0.0,
        "confusion": {f"{d}_{gt}": c for (d, gt), c in confusion.items()},
        "per_signal": {
            "BUY": _per_signal("BUY"),
            "SELL": _per_signal("SELL"),
        },
    }


def _run_random_baseline(
    gts: list[int],
    seed: int = 42,
) -> dict:
    rng = random.Random(seed)
    decisions = [rng.choice(["BUY", "SELL", "HOLD"]) for _ in gts]
    return _build_confusion_and_metrics(decisions, gts)


def _compute_strategy_returns(
    decisions: list[Decision],
    forward_returns: list[float],
) -> dict:
    """Naive per-sample returns: BUY → +r, SELL → -r, HOLD → 0."""
    assert len(decisions) == len(forward_returns)
    rets: list[float] = []
    for d, r in zip(decisions, forward_returns):
        if d == "BUY":
            rets.append(r)
        elif d == "SELL":
            rets.append(-r)
        else:
            rets.append(0.0)

    if not rets:
        return {"samples": 0, "avg_return": 0.0, "stdev": 0.0}

    mean_r = sum(rets) / len(rets)
    variance = sum((x - mean_r) ** 2 for x in rets) / len(rets)
    std = math.sqrt(variance)
    return {
        "samples": len(rets),
        "avg_return": round(mean_r, 6),
        "stdev": round(std, 6),
    }


def run_evaluation(
    split: str = "validate",
    ticker_subset: list[str] | None = None,
    horizon_days: int = 5,
) -> dict:
    cfg = load_config()
    db_path = _get_db_path(cfg)
    start_date, end_date = get_date_range(split)

    if ticker_subset is None:
        tickers = cfg["universe"]["tickers"]
    else:
        tickers = [t.strip().upper() for t in ticker_subset if t.strip()]

    log.info(
        "Running baseline evaluation: split=%s, %s to %s, horizon=%d",
        split,
        start_date,
        end_date,
        horizon_days,
    )

    # Cache OHLCV per ticker
    ohlcv_cache: dict[str, pd.DataFrame | None] = {}

    baseline_decisions: list[Decision] = []
    llm_decisions: list[Decision] = []
    gts: list[int] = []
    fwd_returns: list[float] = []

    per_ticker_counts: dict[str, int] = defaultdict(int)
    per_ticker_correct_baseline: dict[str, int] = defaultdict(int)
    per_ticker_correct_llm: dict[str, int] = defaultdict(int)

    total_rows = 0
    skipped_missing_price = 0
    skipped_forward = 0

    for ticker, trade_date, signal in _iter_technical_signals(db_path, start_date, end_date):
        if ticker not in tickers:
            continue

        total_rows += 1

        df = ohlcv_cache.get(ticker)
        if ticker not in ohlcv_cache:
            df = load_ohlcv(ticker)
            ohlcv_cache[ticker] = df

        if df is None or df.empty or "close" not in df.columns:
            skipped_missing_price += 1
            continue

        fwd = _compute_forward_return(df, trade_date, horizon_days=horizon_days)
        if fwd is None:
            skipped_forward += 1
            continue

        indicators = TechnicalAnalyst._compute_indicators(_filter_ohlcv_before(df, trade_date))
        baseline = TechnicalAnalyst._compute_baseline(indicators)
        llm_decision = _map_signal_to_decision(signal)
        gt = _ground_truth_label(fwd)

        baseline_decisions.append(baseline)
        llm_decisions.append(llm_decision)
        gts.append(gt)
        fwd_returns.append(fwd)

        per_ticker_counts[ticker] += 1
        if _decision_correct(baseline, gt):
            per_ticker_correct_baseline[ticker] += 1
        if _decision_correct(llm_decision, gt):
            per_ticker_correct_llm[ticker] += 1

    log.info(
        "Collected %d samples (skipped_missing_price=%d, skipped_forward=%d)",
        len(gts),
        skipped_missing_price,
        skipped_forward,
    )

    baseline_metrics = _build_confusion_and_metrics(baseline_decisions, gts) if gts else {}
    llm_metrics = _build_confusion_and_metrics(llm_decisions, gts) if gts else {}
    random_metrics = _run_random_baseline(gts) if gts else {}

    baseline_returns = _compute_strategy_returns(baseline_decisions, fwd_returns) if fwd_returns else {}
    llm_returns = _compute_strategy_returns(llm_decisions, fwd_returns) if fwd_returns else {}
    random_returns = {}
    if gts and fwd_returns:
        rng = random.Random(42)
        rnd_decisions = [rng.choice(["BUY", "SELL", "HOLD"]) for _ in gts]
        random_returns = _compute_strategy_returns(rnd_decisions, fwd_returns)

    per_ticker_summary: dict[str, dict] = {}
    for t, n in per_ticker_counts.items():
        if n < 10:
            continue  # avoid tiny-sample noise
        b_corr = per_ticker_correct_baseline.get(t, 0)
        l_corr = per_ticker_correct_llm.get(t, 0)
        per_ticker_summary[t] = {
            "samples": n,
            "baseline_accuracy": round(b_corr / n, 4),
            "llm_accuracy": round(l_corr / n, 4),
        }

    return {
        "split": split,
        "start_date": start_date,
        "end_date": end_date,
        "horizon_days": horizon_days,
        "samples_total_rows": total_rows,
        "samples_used": len(gts),
        "skipped_missing_price": skipped_missing_price,
        "skipped_forward": skipped_forward,
        "baseline": baseline_metrics,
        "llm": llm_metrics,
        "random": random_metrics,
        "returns": {
            "baseline": baseline_returns,
            "llm": llm_returns,
            "random": random_returns,
        },
        "per_ticker": per_ticker_summary,
    }


def _print_report(metrics: dict) -> None:
    print("\n--- Baseline vs LLM Evaluation ---")
    print(
        f"Split:        {metrics['split']} "
        f"({metrics['start_date']} to {metrics['end_date']}), "
        f"horizon={metrics.get('horizon_days', 5)} business days"
    )
    print(f"Rows scanned: {metrics['samples_total_rows']}")
    print(f"Samples used: {metrics['samples_used']}")
    print(f"  Skipped (no price):   {metrics['skipped_missing_price']}")
    print(f"  Skipped (no forward): {metrics['skipped_forward']}")

    def _fmt_block(name: str, block: dict) -> None:
        if not block:
            print(f"\n{name}: no samples")
            return
        print(f"\n{name}:")
        print(f"  Accuracy: {block['accuracy']:.4f} over {block['samples']} samples")
        print("  Per-signal metrics:")
        for dec in ("BUY", "SELL"):
            m = block["per_signal"][dec]
            print(
                f"    {dec}: precision={m['precision']:.4f}, "
                f"recall={m['recall']:.4f}, f1={m['f1']:.4f}, support={m['support']}"
            )

    _fmt_block("Baseline", metrics.get("baseline", {}))
    _fmt_block("LLM", metrics.get("llm", {}))
    _fmt_block("Random", metrics.get("random", {}))

    if metrics.get("baseline") and metrics.get("random"):
        b_acc = metrics["baseline"]["accuracy"]
        r_acc = metrics["random"]["accuracy"]
        print("\nAccuracy comparison:")
        print(f"  Baseline: {b_acc:.4f}")
        print(f"  Random:   {r_acc:.4f}")

    returns = metrics.get("returns", {})
    if returns:
        print("\nNaive per-sample average return (BUY->+r, SELL->-r, HOLD->0):")
        for name in ("baseline", "llm", "random"):
            block = returns.get(name, {})
            if block and block.get("samples", 0) > 0:
                print(
                    f"  {name.capitalize():8s}: "
                    f"avg_return={block['avg_return']:.6f}, "
                    f"stdev={block['stdev']:.6f}, "
                    f"samples={block['samples']}"
                )

    per_ticker = metrics.get("per_ticker", {})
    if per_ticker:
        sorted_tickers = sorted(
            per_ticker.items(),
            key=lambda kv: kv[1]["baseline_accuracy"],
            reverse=True,
        )
        top = sorted_tickers[:5]
        bottom = sorted_tickers[-5:]
        print("\nPer-ticker baseline accuracy (min 10 samples):")
        if top:
            print("  Top 5:")
            for t, s in top:
                print(
                    f"    {t}: baseline={s['baseline_accuracy']:.4f}, "
                    f"llm={s['llm_accuracy']:.4f}, samples={s['samples']}"
                )
        if bottom:
            print("  Bottom 5:")
            for t, s in bottom:
                print(
                    f"    {t}: baseline={s['baseline_accuracy']:.4f}, "
                    f"llm={s['llm_accuracy']:.4f}, samples={s['samples']}"
                )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Evaluate technical baseline vs LLM signal against 5-day returns.",
    )
    parser.add_argument(
        "--split",
        choices=["train", "validate", "test"],
        default="validate",
        help="Backtest split to evaluate (default: validate)",
    )
    parser.add_argument(
        "--tickers",
        type=str,
        help="Optional comma-separated ticker subset (e.g. AAPL,MSFT)",
    )
    parser.add_argument(
        "--horizon",
        type=int,
        default=5,
        help="Forward horizon in business days for returns (default: 5)",
    )
    parser.add_argument(
        "--json-out",
        type=str,
        help="Optional path to write full metrics JSON report",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    subset = args.tickers.split(",") if args.tickers else None
    metrics = run_evaluation(
        split=args.split,
        ticker_subset=subset,
        horizon_days=args.horizon,
    )

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    _print_report(metrics)


if __name__ == "__main__":
    main()

