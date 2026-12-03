"""
backtester.py — Historical backtest engine.

Iterates through trading days in a configurable date range, calls the full
agent pipeline for each ticker, manages a simulated portfolio with commission
costs, and computes performance metrics (Sharpe, max drawdown, win rate).

Usage:
    results = run_backtest(split="validate")          # uses config dates
    results = run_backtest(split="train", starting_capital=200_000)
"""

from __future__ import annotations

import logging
import math
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import pandas as pd

from config.loader import load_config
from utils.trading_calendar import get_trading_days
from db.db import (
    init_backtest_db as db_init_backtest_db,
    open_trade as db_open_trade,
    close_trade as db_close_trade,
    update_position_stop as db_update_position_stop,
    insert_portfolio_snapshot as db_insert_snapshot,
    insert_backtest_run as db_insert_backtest_run,
    finish_backtest_run as db_finish_backtest_run,
)
from pipeline.pipeline import load_ohlcv, _filter_ohlcv_before, get_daily_snapshot
from pipeline.orchestrator import (
    compute_market_regime,
    process_single_ticker,
    _create_agents,
)
from risk.risk_manager import PortfolioState
from risk.exit_rules import evaluate_exit

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class BacktestPosition:
    ticker: str
    direction: str          # "BUY" or "SELL"
    entry_price: float
    shares: int
    stop_price: float
    entry_date: str
    hold_days_target: int
    days_held: int = 0
    trade_id: int = 0       # SQLite trades.id; 0 means not yet persisted


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------


def generate_trading_days(start: str, end: str) -> list[str]:
    """Return NYSE trading session date strings between *start* and *end* (inclusive).

    Delegates to utils.trading_calendar.get_trading_days which excludes weekends
    and NYSE holidays (New Year's, MLK, Presidents', Good Friday, Memorial Day,
    Juneteenth, Independence Day, Labor Day, Thanksgiving, Christmas).
    """
    return get_trading_days(start, end)


def get_date_range(split: str) -> tuple[str, str]:
    """Pull start/end dates for *split* from config.yaml backtest section."""
    cfg = load_config()
    bt = cfg["backtest"]
    if split == "train":
        return bt["train_start"], bt["train_end"]
    if split == "validate":
        return bt["validate_start"], bt["validate_end"]
    if split == "test":
        return bt["test_start"], bt["test_end"]
    raise ValueError(f"Unknown split '{split}'. Use 'train', 'validate', or 'test'.")


# ---------------------------------------------------------------------------
# Price helpers
# ---------------------------------------------------------------------------


def _get_close_price(ticker: str, trade_date: str) -> float | None:
    """Most recent close price strictly before *trade_date*."""
    df = load_ohlcv(ticker)
    if df is None or df.empty:
        return None
    safe = _filter_ohlcv_before(df, trade_date)
    if safe.empty:
        return None
    val = float(safe["close"].iloc[-1])
    return val if not math.isnan(val) else None


# ---------------------------------------------------------------------------
# Portfolio management
# ---------------------------------------------------------------------------


def _revalue_portfolio(
    trade_date: str,
    positions: dict[str, BacktestPosition],
    portfolio: PortfolioState,
) -> None:
    """Recompute total_value from cash + mark-to-market position values."""
    total_value = portfolio.cash
    invested = 0.0

    for pos in positions.values():
        price = _get_close_price(pos.ticker, trade_date)
        if price is None:
            price = pos.entry_price
        market_value = pos.shares * price
        invested += market_value

        if pos.direction == "BUY":
            total_value += market_value
        else:
            total_value -= market_value

    portfolio.invested = invested
    portfolio.total_value = total_value
    portfolio.open_positions = len(positions)
    portfolio.peak_value = max(portfolio.peak_value, portfolio.total_value)


def _open_position(
    ticker: str,
    direction: str,
    entry_price: float,
    shares: int,
    stop_price: float,
    hold_days: int,
    trade_date: str,
    positions: dict[str, BacktestPosition],
    portfolio: PortfolioState,
    commission: float,
    *,
    trader_decision_id: int | None = None,
    backtest_run_id: int | None = None,
    db_path: Path | None = None,
) -> float:
    """Open a new position, deduct cash, return commission paid."""
    comm = entry_price * shares * commission

    if direction == "BUY":
        portfolio.cash -= (entry_price * shares + comm)
    else:
        portfolio.cash += (entry_price * shares - comm)

    pos = BacktestPosition(
        ticker=ticker,
        direction=direction,
        entry_price=entry_price,
        shares=shares,
        stop_price=stop_price,
        entry_date=trade_date,
        hold_days_target=hold_days,
    )
    if db_path is not None:
        trade_id = db_open_trade(
            ticker=ticker,
            direction=direction,
            entry_price=entry_price,
            shares=float(shares),
            hold_days_target=hold_days,
            stop_price=stop_price,
            trader_decision_id=trader_decision_id,
            alpaca_order_id="",
            backtest_run_id=backtest_run_id,
            db_path=db_path,
        )
        pos.trade_id = trade_id
    positions[ticker] = pos
    return comm


def _close_position(
    ticker: str,
    exit_price: float,
    exit_reason: str,
    trade_date: str,
    positions: dict[str, BacktestPosition],
    portfolio: PortfolioState,
    trades_log: list[dict],
    commission: float,
    *,
    db_path: Path | None = None,
) -> float:
    """Close a position, update cash, log the trade. Return commission paid."""
    pos = positions.pop(ticker)
    close_comm = exit_price * pos.shares * commission
    open_comm = pos.entry_price * pos.shares * commission

    if pos.direction == "BUY":
        portfolio.cash += (exit_price * pos.shares - close_comm)
        gross_pnl = (exit_price - pos.entry_price) * pos.shares
    else:
        portfolio.cash -= (exit_price * pos.shares + close_comm)
        gross_pnl = (pos.entry_price - exit_price) * pos.shares

    total_comm = open_comm + close_comm
    net_pnl = gross_pnl - total_comm

    trades_log.append({
        "ticker": ticker,
        "direction": pos.direction,
        "entry_price": pos.entry_price,
        "exit_price": exit_price,
        "shares": pos.shares,
        "entry_date": pos.entry_date,
        "exit_date": trade_date,
        "days_held": pos.days_held,
        "gross_pnl": round(gross_pnl, 2),
        "commission": round(total_comm, 2),
        "net_pnl": round(net_pnl, 2),
        "pnl_pct": round(net_pnl / (pos.entry_price * pos.shares) * 100, 2)
        if pos.entry_price > 0 else 0.0,
        "exit_reason": exit_reason,
    })

    if db_path is not None and pos.trade_id > 0:
        db_close_trade(pos.trade_id, exit_price, exit_reason, db_path=db_path)

    log.info(
        "CLOSED %s %s: net $%.2f (%.2f%%) after %d days [%s]",
        pos.direction, ticker, net_pnl,
        net_pnl / (pos.entry_price * pos.shares) * 100 if pos.entry_price > 0 else 0,
        pos.days_held, exit_reason,
    )
    return close_comm


def _check_exits(
    trade_date: str,
    positions: dict[str, BacktestPosition],
    portfolio: PortfolioState,
    trades_log: list[dict],
    commission: float,
    *,
    db_path: Path | None = None,
    cfg_exits: dict | None = None,
) -> float:
    """Apply the shared exit rules (risk/exit_rules.py) to every position.

    Exits: stop_loss, breakeven_stop, hold_days, time_stop. A breakeven ratchet
    moves the stop in place without closing. Return commission paid.
    """
    if cfg_exits is None:
        cfg_exits = load_config().get("exits")

    to_close: list[tuple[str, float, str]] = []
    total_comm = 0.0

    for ticker, pos in positions.items():
        pos.days_held += 1
        price = _get_close_price(ticker, trade_date)
        if price is None:
            continue

        decision = evaluate_exit(
            direction=pos.direction,
            entry_price=pos.entry_price,
            stop_price=pos.stop_price,
            price=price,
            days_held=pos.days_held,
            hold_days_target=pos.hold_days_target,
            cfg_exits=cfg_exits,
        )

        if decision.exit_reason is not None:
            to_close.append((ticker, price, decision.exit_reason))
        elif decision.new_stop is not None and decision.new_stop != pos.stop_price:
            log.info(
                "BREAKEVEN %s: stop %.2f -> %.2f (close %.2f)",
                ticker, pos.stop_price, decision.new_stop, price,
            )
            pos.stop_price = decision.new_stop
            if db_path is not None and pos.trade_id > 0:
                db_update_position_stop(pos.trade_id, decision.new_stop, db_path=db_path)

    for ticker, exit_price, exit_reason in to_close:
        comm = _close_position(
            ticker, exit_price, exit_reason, trade_date,
            positions, portfolio, trades_log, commission,
            db_path=db_path,
        )
        total_comm += comm

    return total_comm


# ---------------------------------------------------------------------------
# Performance metrics
# ---------------------------------------------------------------------------


def compute_sharpe_ratio(daily_returns: list[float], risk_free_annual: float = 0.0) -> float:
    """Annualized Sharpe ratio from daily returns."""
    if len(daily_returns) < 2:
        return 0.0
    mean_r = sum(daily_returns) / len(daily_returns)
    rf_daily = risk_free_annual / 252
    excess = [r - rf_daily for r in daily_returns]
    mean_excess = sum(excess) / len(excess)
    variance = sum((r - mean_excess) ** 2 for r in excess) / (len(excess) - 1)
    std = math.sqrt(variance) if variance > 0 else 0.0
    if std == 0:
        return 0.0
    return (mean_excess / std) * math.sqrt(252)


def compute_max_drawdown(values: list[float]) -> float:
    """Maximum peak-to-trough drawdown as a negative fraction (e.g., -0.12)."""
    if len(values) < 2:
        return 0.0
    peak = values[0]
    max_dd = 0.0
    for v in values:
        peak = max(peak, v)
        dd = (v - peak) / peak if peak > 0 else 0.0
        max_dd = min(max_dd, dd)
    return max_dd


def compute_metrics(
    equity_curve: list[dict],
    trades_log: list[dict],
    starting_capital: float,
    total_commission: float,
) -> dict:
    """Compute all performance metrics from backtest results."""
    if not equity_curve:
        return _empty_metrics()

    ending_value = equity_curve[-1]["value"]
    total_return_pct = (ending_value - starting_capital) / starting_capital * 100

    values = [e["value"] for e in equity_curve]
    daily_returns: list[float] = []
    for i in range(1, len(values)):
        if values[i - 1] > 0:
            daily_returns.append((values[i] - values[i - 1]) / values[i - 1])

    sharpe = compute_sharpe_ratio(daily_returns)
    max_dd = compute_max_drawdown(values)

    total_trades = len(trades_log)
    profitable = sum(1 for t in trades_log if t["net_pnl"] > 0)
    losing = total_trades - profitable
    win_rate = profitable / total_trades if total_trades > 0 else 0.0

    avg_hold = (
        sum(t["days_held"] for t in trades_log) / total_trades
        if total_trades > 0
        else 0.0
    )

    avg_pnl = (
        sum(t["net_pnl"] for t in trades_log) / total_trades
        if total_trades > 0
        else 0.0
    )

    return {
        "total_return_pct": round(total_return_pct, 2),
        "ending_value": round(ending_value, 2),
        "sharpe_ratio": round(sharpe, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "win_rate": round(win_rate, 4),
        "total_trades": total_trades,
        "profitable_trades": profitable,
        "losing_trades": losing,
        "avg_hold_days": round(avg_hold, 1),
        "avg_pnl_per_trade": round(avg_pnl, 2),
        "total_commission": round(total_commission, 2),
    }


def _empty_metrics() -> dict:
    return {
        "total_return_pct": 0.0,
        "ending_value": 0.0,
        "sharpe_ratio": 0.0,
        "max_drawdown_pct": 0.0,
        "win_rate": 0.0,
        "total_trades": 0,
        "profitable_trades": 0,
        "losing_trades": 0,
        "avg_hold_days": 0.0,
        "avg_pnl_per_trade": 0.0,
        "total_commission": 0.0,
    }


def evaluate_targets(metrics: dict) -> dict:
    """Compare backtest metrics against performance_targets from config."""
    cfg = load_config()
    targets = cfg["performance_targets"]

    return {
        "min_sharpe": {
            "target": targets["min_sharpe"],
            "actual": metrics["sharpe_ratio"],
            "pass": metrics["sharpe_ratio"] >= targets["min_sharpe"],
        },
        "max_drawdown": {
            "target": targets["max_drawdown"] * 100,
            "actual": metrics["max_drawdown_pct"],
            "pass": metrics["max_drawdown_pct"] >= targets["max_drawdown"] * 100,
        },
        "min_win_rate": {
            "target": targets["min_win_rate"],
            "actual": metrics["win_rate"],
            "pass": metrics["win_rate"] >= targets["min_win_rate"],
        },
    }


# ---------------------------------------------------------------------------
# Progress callback helpers
# ---------------------------------------------------------------------------

# Type alias for the optional progress callback
OnProgressCallback = Callable[[dict[str, Any]], None]


def _compute_unrealized_pnl(
    positions: dict[str, BacktestPosition], trade_date: str,
) -> float:
    """Sum unrealized P&L across all open positions."""
    total = 0.0
    for pos in positions.values():
        price = _get_close_price(pos.ticker, trade_date) or pos.entry_price
        if pos.direction == "BUY":
            total += (price - pos.entry_price) * pos.shares
        else:
            total += (pos.entry_price - price) * pos.shares
    return total


# ---------------------------------------------------------------------------
# Main backtest loop
# ---------------------------------------------------------------------------


def run_backtest(
    split: str = "validate",
    *,
    starting_capital: float = 100_000.0,
    pipeline_fn: Callable | None = None,
    use_cache: bool = True,
    tickers_override: list[str] | None = None,
    start_override: str | None = None,
    end_override: str | None = None,
    long_only: bool | None = None,
    on_progress: OnProgressCallback | None = None,
    run_id: int | None = None,
) -> dict:
    """Run a full backtest over a historical date range.

    Args:
        split: Which config date range — "train", "validate", or "test".
        starting_capital: Initial portfolio cash.
        pipeline_fn: Optional override for per-ticker processing.
            Signature: fn(ticker, trade_date, snapshot, regime, portfolio,
                          open_positions, *, agents) -> dict
            Defaults to orchestrator.process_single_ticker.
        use_cache: Enable the LLM response cache (zero-cost replays).
        tickers_override: Subset of tickers to run (None = full universe).
        start_override: Override the split's start date (YYYY-MM-DD).
        end_override: Override the split's end date (YYYY-MM-DD).
        run_id: Optional pre-created backtest_run_id (e.g. from the dashboard).
            When provided, skip creating a new run record.

    Returns:
        Dict with keys: split, start_date, end_date, metrics, targets,
        equity_curve, trades, days_processed.
    """
    cfg = load_config()
    commission = cfg["backtest"]["commission"]
    tickers = tickers_override if tickers_override is not None else cfg["universe"]["tickers"]
    start_date, end_date = get_date_range(split)

    if start_override:
        start_date = start_override
    if end_override:
        end_date = end_override

    # Resolve backtest DB path — uses dedicated backtest_db_path, falls back to db_path
    _logging_cfg = cfg.get("logging", {})
    _db_path_str = _logging_cfg.get("backtest_db_path") or _logging_cfg.get("db_path")
    _db_path: Path | None = Path(_db_path_str) if _db_path_str else None
    if _db_path is not None:
        db_init_backtest_db(_db_path)

    # Register this run in backtest_runs table so UI can list/select it.
    # If caller passed a run_id (e.g. dashboard pre-created it), reuse it.
    _run_id: int | None = run_id
    if _run_id is None and _db_path is not None:
        _run_id = db_insert_backtest_run(
            split=split,
            starting_capital=starting_capital,
            tickers=tickers,
            start_date=start_date,
            end_date=end_date,
            long_only=long_only,
            db_path=_db_path,
        )
        if _run_id is not None and _run_id < 0:
            _run_id = None

    trading_days = generate_trading_days(start_date, end_date)

    if pipeline_fn is None:
        pipeline_fn = process_single_ticker

    # -- Progress callback helper (safe: never kills backtest) --
    def _emit(event: dict[str, Any]) -> None:
        if on_progress is not None:
            try:
                on_progress(event)
            except Exception:
                log.debug("on_progress callback error", exc_info=True)

    log.info(
        "Starting backtest: split=%s, %s to %s (%d days), capital=$%s",
        split, start_date, end_date, len(trading_days), f"{starting_capital:,.0f}",
    )

    _emit({
        "type": "backtest_started",
        "total_days": len(trading_days),
        "start_date": start_date,
        "end_date": end_date,
        "starting_capital": starting_capital,
        "tickers": tickers,
    })

    portfolio = PortfolioState(
        total_value=starting_capital,
        cash=starting_capital,
        invested=0.0,
        peak_value=starting_capital,
        open_positions=0,
        kill_switch_active=False,
    )

    positions: dict[str, BacktestPosition] = {}
    equity_curve: list[dict] = []
    trades_log: list[dict] = []
    total_commission = 0.0
    realized_pnl_running = 0.0
    agents = None

    for day_idx, trade_date in enumerate(trading_days):
        # --- 1. Check exits on existing positions ---
        trades_before = len(trades_log)
        total_commission += _check_exits(
            trade_date, positions, portfolio, trades_log, commission,
            db_path=_db_path,
            cfg_exits=cfg.get("exits"),
        )
        # Accumulate realized P&L from trades closed this day
        for t in trades_log[trades_before:]:
            realized_pnl_running += t["net_pnl"]
            _emit({
                "type": "trade_closed",
                "date": trade_date,
                "ticker": t["ticker"],
                "direction": t["direction"],
                "entry_price": t["entry_price"],
                "exit_price": t["exit_price"],
                "shares": t["shares"],
                "net_pnl": round(t["net_pnl"], 2),
                "pnl_pct": round(t["pnl_pct"], 4),
                "exit_reason": t["exit_reason"],
                "days_held": t["days_held"],
            })

        # --- 2. Revalue portfolio ---
        _revalue_portfolio(trade_date, positions, portfolio)

        # --- 3. Compute market regime ---
        regime = compute_market_regime(trade_date)

        # --- 4. Build open positions list for risk manager ---
        open_pos_dicts = [
            {"ticker": p.ticker, "entry_price": p.entry_price,
             "stop_price": p.stop_price}
            for p in positions.values()
        ]

        # --- 5. Process each ticker ---
        for ticker in tickers:
            if ticker in positions:
                continue

            try:
                snapshot = get_daily_snapshot(ticker, trade_date)
                if agents is None:
                    agents = _create_agents()
                    for agent in agents.values():
                        agent._backtest_mode = True
                        agent._db_path = _db_path
                        agent._backtest_run_id = _run_id
                        if use_cache:
                            agent._use_cache = True

                result = pipeline_fn(
                    ticker, trade_date, snapshot, regime, portfolio,
                    open_pos_dicts, agents=agents, long_only=long_only,
                )

                risk = result.get("risk", {})
                decision = result.get("decision", {})
                trader_decision_id = result.get("trader_decision_id")

                if risk.get("approved") and decision.get("decision") in ("BUY", "SELL"):
                    entry_price = snapshot.get("ohlcv_today", {}).get("close")
                    if entry_price and entry_price > 0:
                        total_commission += _open_position(
                            ticker=ticker,
                            direction=decision["decision"],
                            entry_price=entry_price,
                            shares=risk["approved_shares"],
                            stop_price=risk["stop_price"],
                            hold_days=decision.get("hold_days", 5),
                            trade_date=trade_date,
                            positions=positions,
                            portfolio=portfolio,
                            commission=commission,
                            trader_decision_id=trader_decision_id,
                            backtest_run_id=_run_id,
                            db_path=_db_path,
                        )
                        log.info(
                            "OPENED %s %s: %d shares @ $%.2f",
                            decision["decision"], ticker,
                            risk["approved_shares"], entry_price,
                        )
                        _emit({
                            "type": "trade_opened",
                            "date": trade_date,
                            "ticker": ticker,
                            "direction": decision["decision"],
                            "entry_price": entry_price,
                            "shares": risk["approved_shares"],
                            "stop_price": risk["stop_price"],
                            "hold_days_target": decision.get("hold_days", 5),
                        })

            except Exception as exc:
                log.debug("Skipping %s on %s: %s", ticker, trade_date, exc)

        # --- 6. Record daily equity and portfolio snapshot ---
        _revalue_portfolio(trade_date, positions, portfolio)
        equity_point = {"date": trade_date, "value": round(portfolio.total_value, 2)}
        equity_curve.append(equity_point)

        unrealized_pnl = _compute_unrealized_pnl(positions, trade_date)

        if _db_path is not None:
            drawdown = (
                (portfolio.total_value - portfolio.peak_value) / portfolio.peak_value
                if portfolio.peak_value > 0 else 0.0
            )
            db_insert_snapshot(
                total_value=portfolio.total_value,
                cash=portfolio.cash,
                invested=portfolio.invested,
                drawdown_pct=drawdown,
                open_positions=len(positions),
                starting_capital=starting_capital,
                realized_pnl=round(realized_pnl_running, 2),
                unrealized_pnl=round(unrealized_pnl, 2),
                commission_paid=round(total_commission, 2),
                backtest_run_id=_run_id,
                db_path=_db_path,
            )

        # Emit day_complete progress event
        _emit({
            "type": "day_complete",
            "day_index": day_idx,
            "total_days": len(trading_days),
            "date": trade_date,
            "portfolio_value": round(portfolio.total_value, 2),
            "cash": round(portfolio.cash, 2),
            "realized_pnl": round(realized_pnl_running, 2),
            "unrealized_pnl": round(unrealized_pnl, 2),
            "total_pnl": round(realized_pnl_running + unrealized_pnl, 2),
            "open_positions": [
                {
                    "ticker": p.ticker,
                    "direction": p.direction,
                    "entry_price": p.entry_price,
                    "shares": p.shares,
                    "entry_date": p.entry_date,
                    "days_held": p.days_held,
                    "current_price": _get_close_price(p.ticker, trade_date) or p.entry_price,
                }
                for p in positions.values()
            ],
            "equity_point": equity_point,
            "total_trades": len(trades_log),
        })

        if (day_idx + 1) % 50 == 0:
            log.info(
                "Day %d/%d (%s): portfolio $%s, positions %d",
                day_idx + 1, len(trading_days), trade_date,
                f"{portfolio.total_value:,.0f}", len(positions),
            )

    # --- Force-close any remaining positions at end of backtest ---
    last_day = trading_days[-1] if trading_days else end_date
    remaining = list(positions.keys())
    for ticker in remaining:
        price = _get_close_price(ticker, last_day)
        if price is None:
            price = positions[ticker].entry_price
        total_commission += _close_position(
            ticker, price, "backtest_end", last_day,
            positions, portfolio, trades_log, commission,
            db_path=_db_path,
        )

    _revalue_portfolio(last_day, positions, portfolio)

    metrics = compute_metrics(equity_curve, trades_log, starting_capital, total_commission)
    targets = evaluate_targets(metrics)

    log.info("Backtest complete: %s", _format_summary(metrics, targets))

    if _db_path is not None and _run_id is not None:
        db_finish_backtest_run(_run_id, status="completed", db_path=_db_path)

    _emit({
        "type": "backtest_complete",
        "metrics": metrics,
        "targets": targets,
        "total_trades": len(trades_log),
        "days_processed": len(trading_days),
        "starting_capital": starting_capital,
        "ending_value": metrics.get("ending_value", portfolio.total_value),
    })

    return {
        "split": split,
        "start_date": start_date,
        "end_date": end_date,
        "starting_capital": starting_capital,
        "metrics": metrics,
        "targets": targets,
        "equity_curve": equity_curve,
        "trades": trades_log,
        "days_processed": len(trading_days),
    }


def _format_summary(metrics: dict, targets: dict) -> str:
    parts = [
        f"Return={metrics['total_return_pct']:.1f}%",
        f"Sharpe={metrics['sharpe_ratio']:.2f}",
        f"MaxDD={metrics['max_drawdown_pct']:.1f}%",
        f"WinRate={metrics['win_rate']:.1%}",
        f"Trades={metrics['total_trades']}",
    ]
    target_pass = all(t["pass"] for t in targets.values())
    parts.append(f"Targets={'PASS' if target_pass else 'FAIL'}")
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    from utils.llm_cache import estimate_backtest_cost

    parser = argparse.ArgumentParser(description="AI-Assisted Trading Backtester")
    parser.add_argument(
        "--split", choices=["train", "validate", "test"],
        default="validate", help="Date range split (default: validate)",
    )
    parser.add_argument("--start", type=str, help="Override start date (YYYY-MM-DD)")
    parser.add_argument("--end", type=str, help="Override end date (YYYY-MM-DD)")
    parser.add_argument(
        "--no-cache", action="store_true",
        help="Disable LLM response cache (fresh API calls only)",
    )
    parser.add_argument(
        "--tickers", type=str,
        help="Comma-separated ticker subset (e.g. AAPL,MSFT,NVDA)",
    )
    parser.add_argument(
        "--capital", type=float, default=2000.0,
        help="Starting portfolio capital in USD (default: 2000)",
    )
    parser.add_argument(
        "--long-only", action=argparse.BooleanOptionalAction, default=None,
        help="Override config risk.long_only (default: read from config, usually true)",
    )
    parser.add_argument(
        "--baseline", action="store_true",
        help="A/B baseline: disable hard vetoes, breakeven ratchet and time stop "
             "(stop_loss + hold_days only). Run with and without on cached LLM "
             "responses to measure the rules at zero API cost.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Estimate API cost without making any calls",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    ticker_list = args.tickers.split(",") if args.tickers else None

    if args.baseline:
        from config.loader import set_config_overrides
        set_config_overrides({
            "vetoes": {"enabled": False},
            "exits": {"breakeven_trigger_r": None, "time_stop_days": None},
        })
        log.info("BASELINE mode: vetoes off, breakeven ratchet off, time stop off")

    if args.dry_run:
        est = estimate_backtest_cost(
            args.split,
            tickers=ticker_list,
            start_override=args.start,
            end_override=args.end,
        )
        print("\n--- Backtest Cost Estimate ---")
        print(f"  Split:          {est['split']} ({est['start_date']} to {est['end_date']})")
        print(f"  Trading days:   {est['trading_days']}")
        print(f"  Tickers:        {est['tickers']}")
        print(f"  Total calls:    {est['total_combinations']}")
        print(f"  Cached:         {est['cached_combinations']}")
        print(f"  Uncached:       {est['uncached_combinations']}")
        bt_models = est["backtest_models"]
        print(f"  Models:         {bt_models['analyst']} (analyst), {bt_models['researcher']} (researcher)")
        print(f"  Paid tier est:  ${est['estimated_cost_usd']:.2f}")
        if est.get("free_tier_note"):
            print(f"  Note:           {est['free_tier_note']}")
        print(f"  Estimated time: {est['estimated_minutes']:.1f} minutes")
        print("-----------------------------\n")
        sys.exit(0)

    # --- Cache stats: count entries before run to measure hits on second run ---
    _cache_before = 0
    try:
        from db.db import _connect as _db_connect
        _c = _db_connect()
        _cache_before = _c.execute("SELECT COUNT(*) FROM llm_response_cache").fetchone()[0]
        _c.close()
    except Exception:
        pass

    results = run_backtest(
        split=args.split,
        starting_capital=args.capital,
        use_cache=not args.no_cache,
        tickers_override=ticker_list,
        start_override=args.start,
        end_override=args.end,
        long_only=args.long_only,
    )

    _cache_after = 0
    try:
        _c = _db_connect()
        _cache_after = _c.execute("SELECT COUNT(*) FROM llm_response_cache").fetchone()[0]
        _c.close()
    except Exception:
        pass

    m = results["metrics"]
    sc = results["starting_capital"]
    ending = m["ending_value"]
    gross_pnl = ending - sc
    total_comm = m["total_commission"]
    pnl_pct = (gross_pnl / sc * 100) if sc > 0 else 0.0
    sign = "+" if gross_pnl >= 0 else ""

    _new_writes = _cache_after - _cache_before
    _cache_hits = "N/A (--no-cache)" if args.no_cache else (
        f"before={_cache_before}, after={_cache_after}, "
        f"new_writes={_new_writes}"
        + (" (all hits, 0 new writes)" if _new_writes == 0 and _cache_before > 0 else "")
    )

    print(f"\n=== PORTFOLIO SUMMARY ===")
    print(f"Split:               {results['split']} ({results['start_date']} to {results['end_date']})")
    print(f"Long-only mode:      {'yes (config)' if args.long_only is None else ('yes' if args.long_only else 'NO (overridden)')}")
    print(f"Days processed:      {results['days_processed']}")
    print(f"Starting capital:    ${sc:>10,.2f}")
    print(f"Ending value:        ${ending:>10,.2f}")
    print(f"Total P&L:           {sign}${gross_pnl:,.2f} ({sign}{pnl_pct:.2f}%)")
    print(f"Total commission:    ${total_comm:,.2f}")
    print(f"Sharpe ratio:        {m['sharpe_ratio']:.2f}")
    print(f"Max drawdown:        {m['max_drawdown_pct']:.2f}%")
    print(f"Win rate:            {m['win_rate']:.1%}")
    print(f"LLM cache:           {_cache_hits}")

    trades = results.get("trades", [])
    print(f"\n=== TRADE LOG ({len(trades)} trades) ===")
    if trades:
        print(f"{'DATE':<12} {'TICKER':<7} {'DIR':<5} {'SHARES':>6}  {'ENTRY':>8}  {'EXIT':>8}  {'P&L':>9}  REASON")
        print("-" * 72)
        for t in trades:
            sign_t = "+" if t["net_pnl"] >= 0 else ""
            print(
                f"{t['exit_date']:<12} {t['ticker']:<7} {t['direction']:<5} "
                f"{t['shares']:>6}  ${t['entry_price']:>7,.2f}  ${t['exit_price']:>7,.2f}  "
                f"{sign_t}${t['net_pnl']:>8,.2f}  {t['exit_reason']}"
            )
    else:
        print("  No trades executed.")

    cfg_local = load_config()
    risk_cfg = cfg_local["risk"]
    conv_cfg = cfg_local["conviction_sizing"]
    print(f"\n=== POSITION SIZING USED (capital=${sc:,.0f}) ===")
    print(f"Per-trade max:   ${risk_cfg['max_position_pct'] * sc:>8,.2f}  ({risk_cfg['max_position_pct']*100:.0f}% of ${sc:,.0f})")
    print(f"Conviction 8+:   ${conv_cfg['high_pct'] * sc:>8,.2f}  ({conv_cfg['high_pct']*100:.0f}%)")
    print(f"Conviction 6-7:  ${conv_cfg['medium_pct'] * sc:>8,.2f}  ({conv_cfg['medium_pct']*100:.0f}%)")
    print(f"Conviction <=5:  ${conv_cfg['low_pct'] * sc:>8,.2f}  ({conv_cfg['low_pct']*100:.0f}%)")
    print()
