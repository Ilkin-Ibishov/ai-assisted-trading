"""
scheduler.py — Job scheduler for the AI-assisted trading system.

Registers three recurring jobs:
    1. run_health_check  — 09:15 ET daily, probes all external services
    2. morning_run       — 09:20 ET daily, runs the full agent pipeline
    3. stop_loss_monitor — every 5 minutes, checks open positions during market hours
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import schedule

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config
from db.db import (
    close_trade,
    get_trade,
    update_position_stop,
    expire_stale_pending_trades,
    get_latest_health_check,
    get_open_positions,
    get_parse_failure_rate,
    get_trade_history,
    init_db,
    insert_health_check,
)
from execution.executor import execute_exit, get_current_prices
from pipeline.orchestrator import run_daily_pipeline
from risk.exit_rules import evaluate_exit
from utils.trading_calendar import get_trading_days
from utils.telegram_bot import send_alert

log = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
_MARKET_OPEN = 9 * 60 + 30   # 09:30 in minutes
_MARKET_CLOSE = 16 * 60       # 16:00 in minutes


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------


def run_health_check() -> dict:
    """Probe all external services and record results to system_health.

    Returns a dict of boolean statuses for each service.
    """
    log.info("Running health check")

    claude_ok = _probe_claude()
    alpaca_ok = _probe_alpaca()
    yfinance_ok = _probe_yfinance()
    data_fresh = _check_data_freshness()
    disk_space_ok = _check_disk_space()
    prompt_files_ok = _check_prompt_files()

    prev = get_latest_health_check()
    kill_switch_on = bool(prev and prev.get("kill_switch_on"))

    notes = json.dumps({
        "type": "scheduled health check",
        "disk_space_ok": disk_space_ok,
        "prompt_files_ok": prompt_files_ok,
    })

    insert_health_check(
        claude_ok=int(claude_ok),
        alpaca_ok=int(alpaca_ok),
        yfinance_ok=int(yfinance_ok),
        data_fresh=int(data_fresh),
        kill_switch_on=int(kill_switch_on),
        notes=notes,
    )

    log.info(
        "Health check complete: claude=%s alpaca=%s yfinance=%s data=%s "
        "disk=%s prompts=%s kill_switch=%s",
        claude_ok, alpaca_ok, yfinance_ok, data_fresh,
        disk_space_ok, prompt_files_ok, kill_switch_on,
    )

    return {
        "claude_api_ok": claude_ok,
        "alpaca_api_ok": alpaca_ok,
        "yfinance_ok": yfinance_ok,
        "data_fresh": data_fresh,
        "disk_space_ok": disk_space_ok,
        "prompt_files_ok": prompt_files_ok,
        "kill_switch_on": kill_switch_on,
    }


def _probe_claude() -> bool:
    try:
        from agents.llm_provider.llm_factory import get_provider
        get_provider("claude-haiku-4-5-20251001")
        return True
    except Exception as exc:
        log.warning("Claude API probe failed: %s", exc)
        return False


def _probe_alpaca() -> bool:
    try:
        from execution.broker_factory import get_broker
        get_broker().is_market_open()
        return True
    except Exception as exc:
        log.warning("Alpaca API probe failed: %s", exc)
        return False


def _probe_yfinance() -> bool:
    try:
        import yfinance as yf
        info = yf.Ticker("AAPL").info
        return bool(info)
    except Exception as exc:
        log.warning("yfinance probe failed: %s", exc)
        return False


def _check_data_freshness() -> bool:
    """Return True if at least one parquet file was modified within 48 hours.

    Uses ``DATA_DIR`` when set (Railway volume: ``/data/data`` per start.sh) so
    freshness matches ``pipeline.pipeline.OHLCV_CACHE_DIR``; default ``data``.
    """
    data_dir = Path(os.environ.get("DATA_DIR", "data")) / "ohlcv"
    if not data_dir.exists():
        return False

    now = datetime.now().timestamp()
    cutoff = 48 * 3600
    for pq in data_dir.glob("*.parquet"):
        if now - pq.stat().st_mtime < cutoff:
            return True

    return False


_MIN_DISK_BYTES = 500 * 1024 * 1024  # 500 MB


def _check_disk_space() -> bool:
    """Return True if free disk space on the project partition exceeds 500 MB."""
    try:
        usage = shutil.disk_usage(Path(_PROJECT_ROOT))
        if usage.free < _MIN_DISK_BYTES:
            log.warning(
                "Low disk space: %d MB free (minimum 500 MB)",
                usage.free // (1024 * 1024),
            )
            return False
        return True
    except OSError as exc:
        log.warning("Disk space check failed: %s", exc)
        return False


def _check_prompt_files() -> bool:
    """Return True if every prompt file referenced in config exists on disk."""
    cfg = load_config()
    prompts_dir = Path("prompts")
    all_ok = True
    for agent_key, version in cfg["prompts"].items():
        path = prompts_dir / f"{version}.txt"
        if not path.exists():
            log.warning("Missing prompt file: %s (agent_key=%s)", path, agent_key)
            all_ok = False
    return all_ok


# ---------------------------------------------------------------------------
# Morning run
# ---------------------------------------------------------------------------


def morning_run() -> None:
    """Execute the daily trading pipeline.

    Runs a health check first and aborts if critical services are down.
    """
    trade_date = datetime.now(ET).strftime("%Y-%m-%d")
    log.info("Morning run starting for %s", trade_date)

    health = run_health_check()

    if not health["claude_api_ok"]:
        log.error("ABORT: Claude API is down — skipping morning run")
        send_alert(
            f"Morning run ABORTED — {trade_date}\nClaude API is down.",
            level="ERROR",
        )
        return

    if not health["alpaca_api_ok"]:
        log.error("ABORT: Alpaca API is down — skipping morning run")
        send_alert(
            f"Morning run ABORTED — {trade_date}\nAlpaca API is down.",
            level="ERROR",
        )
        return

    if health["kill_switch_on"]:
        log.error("ABORT: Kill switch is active — skipping morning run")
        send_alert(
            f"Morning run ABORTED — {trade_date}\n"
            f"Kill switch is active. Manual reset required.",
            level="CRITICAL",
        )
        return

    if not health["yfinance_ok"]:
        log.warning("yfinance is down — fundamentals agent will degrade")

    if not health["data_fresh"]:
        log.warning("OHLCV data is stale — signals may use outdated prices")

    if not health["disk_space_ok"]:
        log.warning("Low disk space — log writes may fail")

    if not health["prompt_files_ok"]:
        log.warning("One or more prompt files missing — agent calls may fail")

    expired_count = expire_stale_pending_trades()
    if expired_count > 0:
        log.info("Expired %d stale pending trades", expired_count)

    try:
        result = run_daily_pipeline(trade_date)
        log.info("Morning run complete: %s", result.get("summary", "no summary"))
        ticker_results = result.get("results", {})
        buys  = sum(1 for r in ticker_results.values() if r.get("decision") == "BUY")
        sells = sum(1 for r in ticker_results.values() if r.get("decision") == "SELL")
        holds = sum(1 for r in ticker_results.values() if r.get("decision") == "HOLD")
        send_alert(
            f"Morning run complete — {trade_date}\n"
            f"BUY: {buys}  SELL: {sells}  HOLD: {holds}",
            level="INFO",
        )
    except Exception as exc:
        log.error("Morning run failed: %s", exc)


# ---------------------------------------------------------------------------
# Stop-loss monitor
# ---------------------------------------------------------------------------


def _trading_days_held(entry_ts: str | None, today: str) -> int:
    """Trading sessions completed after the entry date, up to *today* inclusive."""
    if not entry_ts:
        return 0
    try:
        entry_dt = datetime.fromisoformat(str(entry_ts).replace("Z", "+00:00"))
        if entry_dt.tzinfo is None:
            entry_dt = entry_dt.replace(tzinfo=ZoneInfo("UTC"))
        entry_date = entry_dt.astimezone(ET).date()
    except ValueError:
        log.warning("Unparseable entry_ts %r — treating as 0 days held", entry_ts)
        return 0
    start = (entry_date + timedelta(days=1)).isoformat()
    if start > today:
        return 0
    return len(get_trading_days(start, today))


def _time_exits_allowed(now_et: datetime, exits_cfg: dict) -> bool:
    """hold_days / time_stop fire only near the close, matching close-based backtest exits."""
    after = (exits_cfg or {}).get("time_exit_after_et", "15:45")
    try:
        hh, mm = (int(x) for x in str(after).split(":"))
    except ValueError:
        hh, mm = 15, 45
    return now_et.hour * 60 + now_et.minute >= hh * 60 + mm


def exit_monitor() -> None:
    """Apply the shared exit rules (risk/exit_rules.py) to every open position.

    Runs during market hours. Stops (initial and breakeven) fire any time;
    hold_days and time_stop fire only after exits.time_exit_after_et. A
    breakeven ratchet moves the stop in the DB without trading.
    """
    now_et = datetime.now(ET)
    minutes = now_et.hour * 60 + now_et.minute
    if minutes < _MARKET_OPEN or minutes >= _MARKET_CLOSE:
        return

    positions = get_open_positions()
    if not positions:
        return

    tickers = [p["ticker"] for p in positions]
    prices = get_current_prices(tickers)
    if not prices:
        log.warning("Exit monitor: could not fetch any prices")
        return

    exits_cfg = load_config().get("exits") or {}
    today = now_et.strftime("%Y-%m-%d")
    time_ok = _time_exits_allowed(now_et, exits_cfg)

    for pos in positions:
        ticker = pos["ticker"]
        trade_id = pos.get("trade_id")
        price = prices.get(ticker)
        if trade_id is None or price is None or not pos.get("entry_price"):
            continue

        trade = get_trade(trade_id) or {}
        direction = trade.get("direction") or "BUY"
        days_held = _trading_days_held(pos.get("entry_ts"), today)

        decision = evaluate_exit(
            direction=direction,
            entry_price=float(pos["entry_price"]),
            stop_price=pos.get("stop_price"),
            price=float(price),
            days_held=days_held,
            hold_days_target=trade.get("hold_days_target"),
            cfg_exits=exits_cfg,
            time_exits_allowed=time_ok,
        )

        if decision.new_stop is not None and decision.new_stop != pos.get("stop_price"):
            if update_position_stop(trade_id, decision.new_stop):
                log.info("BREAKEVEN %s: stop -> $%.2f (price $%.2f)", ticker, decision.new_stop, price)
                send_alert(
                    f"STOP MOVED TO BREAKEVEN — {ticker}\n"
                    f"New stop ${decision.new_stop:.2f} (price ${price:.2f})",
                    level="TRADE",
                )
            continue

        if decision.exit_reason is None:
            continue

        reason = decision.exit_reason
        result = execute_exit(ticker, direction, int(pos["shares"]))
        if result.success:
            exit_price = result.filled_price or price
            close_trade(trade_id, exit_price=exit_price, exit_reason=reason)
            log.warning("EXIT [%s] executed: %s at $%.2f after %d days", reason, ticker, exit_price, days_held)
            send_alert(
                f"EXIT ({reason}) — {ticker}\nClosed at ${exit_price:.2f} after {days_held}d",
                level="LOSS" if reason == "stop_loss" else "TRADE",
            )
        else:
            log.error("EXIT ORDER FAILED [%s] for %s: %s — position still open", reason, ticker, result.error)
            send_alert(
                f"EXIT FAILED ({reason}) — {ticker}\n"
                f"Error: {result.error}\n"
                f"Position still open — manual action required.",
                level="ERROR",
            )


# Backwards-compatible name.
stop_loss_monitor = exit_monitor


# ---------------------------------------------------------------------------
# Daily summary
# ---------------------------------------------------------------------------


def daily_summary() -> None:
    """Send end-of-day P&L summary via Telegram at 16:15 ET."""
    today = datetime.now(ET).strftime("%Y-%m-%d")
    try:
        positions   = get_open_positions()
        history     = get_trade_history(ticker=None, limit=50)
        closed_today = [
            t for t in history
            if str(t.get("closed_at", "")).startswith(today)
        ]
        fail_stats  = get_parse_failure_rate()
        fail_rate   = fail_stats.get("failure_rate_pct", 0.0)
        pnl = sum(
            (t.get("exit_price", 0) - t.get("entry_price", 0)) * t.get("shares", 0)
            for t in closed_today
        )
        send_alert(
            f"DAILY SUMMARY — {today}\n"
            f"Trades closed: {len(closed_today)}\n"
            f"Realized P&L: ${pnl:+.2f}\n"
            f"Open positions: {len(positions)}\n"
            f"Parse failures: {fail_rate:.1f}%",
            level="INFO",
        )
    except Exception as exc:
        log.warning("daily_summary failed: %s", exc)


# ---------------------------------------------------------------------------
# Scheduler entrypoint
# ---------------------------------------------------------------------------


def start_scheduler() -> None:
    """Register all jobs and run the schedule loop."""
    cfg = load_config()
    tz_name = cfg["scheduler"]["timezone"]
    health_time = cfg["scheduler"]["health_check_time_et"]
    run_time = cfg["scheduler"]["run_time_et"]

    schedule.every().day.at(health_time, tz=tz_name).do(run_health_check)
    schedule.every().day.at(run_time, tz=tz_name).do(morning_run)
    schedule.every(5).minutes.do(exit_monitor)
    schedule.every().day.at("16:15", tz=tz_name).do(daily_summary)

    log.info(
        "Scheduler started: health@%s ET, pipeline@%s ET, exit monitor every 5min, summary@16:15 ET",
        health_time, run_time,
    )

    while True:
        schedule.run_pending()
        time.sleep(30)


# ---------------------------------------------------------------------------
# Thread wrapper (for running inside FastAPI process)
# ---------------------------------------------------------------------------

def start_scheduler_thread() -> "threading.Thread":
    """Launch ``start_scheduler()`` in a daemon thread with crash recovery.

    If the scheduler raises an unhandled exception the wrapper sends a
    Telegram alert and re-raises so the thread terminates visibly.
    """
    import threading

    def _run() -> None:
        try:
            start_scheduler()
        except Exception as exc:
            log.critical("Scheduler thread crashed: %s", exc, exc_info=True)
            try:
                send_alert(f"SCHEDULER CRASH: {exc}")
            except Exception:
                pass
            raise

    t = threading.Thread(target=_run, daemon=True, name="trading-scheduler")
    t.start()
    log.info("Scheduler daemon thread started (tid=%s)", t.ident)
    return t


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    init_db()
    start_scheduler()
