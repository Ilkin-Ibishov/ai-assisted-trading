"""
main.py — FastAPI dashboard backend for the AI-assisted trading system.

Provides JSON API routes for the frontend.  All database access goes through
public db.py functions.  All trade execution goes through execution/executor.py.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config
from db.db import (
    expire_stale_pending_trades,
    get_cost_summary,
    get_latest_health_check,
    get_latest_snapshot,
    get_open_positions,
    get_pending_trades,
    get_ticker_detail,
    get_today_signals,
    get_trade_history,
    approve_pending_trade,
    init_db,
    reject_pending_trade,
)
from execution.executor import execute_approved_trade
from risk.risk_manager import check_kill_switch, reset_kill_switch

log = logging.getLogger(__name__)

app = FastAPI(title="AI Trading Dashboard", version="0.1.0")

_scheduler_thread = None


# ---------------------------------------------------------------------------
# Startup event
# ---------------------------------------------------------------------------


@app.on_event("startup")
def on_startup() -> None:
    """Initialise DB schema, bootstrap data, and start scheduler."""
    global _scheduler_thread
    init_db()
    log.info("Database initialised (startup)")

    # Bootstrap OHLCV cache in background if empty (first deploy)
    _maybe_bootstrap_ohlcv()

    if os.environ.get("DISABLE_SCHEDULER") != "1":
        from scheduler.scheduler import start_scheduler_thread
        _scheduler_thread = start_scheduler_thread()


def _maybe_bootstrap_ohlcv() -> None:
    """Fetch OHLCV data in a background thread if cache dir is empty."""
    import threading

    data_dir = Path(os.environ.get("DATA_DIR", "data")) / "ohlcv"
    if data_dir.exists() and any(data_dir.iterdir()):
        log.info("OHLCV cache exists — skipping bootstrap")
        return

    def _fetch() -> None:
        try:
            from pipeline.pipeline import fetch_ohlcv
            cfg = load_config()
            tickers = cfg["universe"]["tickers"]
            log.info("Bootstrapping OHLCV data for %d tickers...", len(tickers))
            fetch_ohlcv(tickers, "2024-01-01", "2026-12-31")
            log.info("OHLCV bootstrap complete")
        except Exception as exc:
            log.error("OHLCV bootstrap failed (non-fatal): %s", exc)

    t = threading.Thread(target=_fetch, daemon=True, name="ohlcv-bootstrap")
    t.start()


# ---------------------------------------------------------------------------
# GET /health — lightweight liveness probe (Railway / Docker HEALTHCHECK)
# ---------------------------------------------------------------------------


@app.get("/health")
def health() -> dict:
    """Lightweight liveness check for container orchestrators."""
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# GET /api/scheduler/status
# ---------------------------------------------------------------------------


@app.get("/api/scheduler/status")
def api_scheduler_status() -> dict:
    """Return scheduler thread liveness and upcoming job schedule."""
    import schedule as _schedule

    alive = _scheduler_thread is not None and _scheduler_thread.is_alive()
    jobs = []
    for job in _schedule.jobs:
        name = getattr(job.job_func, "__name__", str(job.job_func))
        jobs.append({
            "name": name,
            "next_run": str(job.next_run) if job.next_run else None,
        })
    return {"alive": alive, "jobs": jobs}


# ---------------------------------------------------------------------------
# Backtest API
# ---------------------------------------------------------------------------

_backtest_status: dict = {"running": False, "result": None, "error": None}


class BacktestRequest(BaseModel):
    """Parameters for a backtest run."""
    split: str = "validate"
    starting_capital: float = 2000.0
    tickers: list[str] | None = None
    start_date: str | None = None
    end_date: str | None = None
    long_only: bool | None = None


def _execute_backtest(req: BacktestRequest) -> None:
    """Run backtest in background; update ``_backtest_status`` when done."""
    from backtest.backtester import run_backtest

    try:
        result = run_backtest(
            split=req.split,
            starting_capital=req.starting_capital,
            use_cache=True,
            tickers_override=req.tickers,
            start_override=req.start_date,
            end_override=req.end_date,
            long_only=req.long_only,
        )
        _backtest_status["result"] = result
        _backtest_status["error"] = None
    except Exception as exc:
        log.error("Backtest failed: %s", exc, exc_info=True)
        _backtest_status["result"] = None
        _backtest_status["error"] = str(exc)
    finally:
        _backtest_status["running"] = False


@app.post("/api/backtest/run")
def api_backtest_run(req: BacktestRequest, bg: BackgroundTasks) -> dict:
    """Start a backtest as a background task. Only one can run at a time."""
    if _backtest_status["running"]:
        raise HTTPException(status_code=409, detail="A backtest is already running")
    _backtest_status["running"] = True
    _backtest_status["result"] = None
    _backtest_status["error"] = None
    bg.add_task(_execute_backtest, req)
    return {"status": "started"}


@app.get("/api/backtest/status")
def api_backtest_status() -> dict:
    """Return current backtest status: running, result, or error."""
    return _backtest_status


# ---------------------------------------------------------------------------
# GET /api/portfolio
# ---------------------------------------------------------------------------


@app.get("/api/portfolio")
def api_portfolio() -> dict:
    """Return the latest portfolio snapshot (cash, equity, P&L, drawdown)."""
    snap = get_latest_snapshot()
    if not snap:
        return {"snapshot": None}
    return {"snapshot": snap}


# ---------------------------------------------------------------------------
# GET /api/logs
# ---------------------------------------------------------------------------


def _resolve_log_dir() -> Path:
    """Resolve log directory from LOG_DIR env var, config, or fallback."""
    env = os.environ.get("LOG_DIR")
    if env:
        return Path(env)
    try:
        cfg = load_config()
        return Path(cfg["logging"]["log_dir"])
    except Exception:
        return Path("logs")


def _tail_lines(filepath: Path, n: int) -> list[str]:
    """Read the last *n* lines from a file efficiently."""
    if not filepath.exists():
        return []
    try:
        with open(filepath, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            # Read up to 512KB from the end — plenty for 100-200 JSON lines
            chunk_size = min(size, 512 * 1024)
            f.seek(size - chunk_size)
            data = f.read().decode("utf-8", errors="replace")
        lines = data.splitlines()
        return lines[-n:] if len(lines) > n else lines
    except OSError as exc:
        log.error("Failed to tail log file %s: %s", filepath, exc)
        return []


@app.get("/api/logs")
def api_logs(
    lines: int = Query(default=100, ge=1, le=500),
    date: Optional[str] = Query(default=None, description="YYYY-MM-DD; defaults to today"),
) -> dict:
    """Return the last N JSON log entries from a daily log file."""
    if date is None:
        date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    log_dir = _resolve_log_dir()
    log_file = log_dir / f"{date}.json"

    raw_lines = _tail_lines(log_file, lines)
    entries = []
    for line in raw_lines:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            entries.append({"raw": line})

    return {"date": date, "count": len(entries), "entries": entries}


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class RejectBody(BaseModel):
    """Body for POST /api/reject/{trade_id}."""
    reason: str = "No reason provided"


class KillSwitchResetBody(BaseModel):
    """Body for POST /api/health/reset-kill-switch."""
    confirmed: bool = False


# ---------------------------------------------------------------------------
# GET /api/universe
# ---------------------------------------------------------------------------


@app.get("/api/universe")
def api_universe(
    trade_date: Optional[str] = Query(
        default=None,
        description="YYYY-MM-DD; defaults to today UTC",
    ),
) -> dict:
    """Return today's agent signals for all tickers in the universe."""
    if trade_date is None:
        trade_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    signals = get_today_signals(trade_date)
    return {"trade_date": trade_date, "signals": signals}


# ---------------------------------------------------------------------------
# GET /api/ticker/{ticker}
# ---------------------------------------------------------------------------


@app.get("/api/ticker/{ticker}")
def api_ticker(
    ticker: str,
    trade_date: Optional[str] = Query(
        default=None,
        description="YYYY-MM-DD; defaults to today UTC",
    ),
) -> dict:
    """Return full agent detail for one ticker: signals, researchers, decision."""
    if trade_date is None:
        trade_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    detail = get_ticker_detail(ticker.upper(), trade_date)
    detail["ticker"] = ticker.upper()
    detail["trade_date"] = trade_date
    return detail


# ---------------------------------------------------------------------------
# GET /api/pending
# ---------------------------------------------------------------------------


@app.get("/api/pending")
def api_pending() -> dict:
    """Return all pending trades that have not yet expired."""
    expire_stale_pending_trades()
    trades = get_pending_trades()
    return {"trades": trades}


# ---------------------------------------------------------------------------
# POST /api/approve/{trade_id}
# ---------------------------------------------------------------------------


@app.post("/api/approve/{trade_id}")
def api_approve(trade_id: int) -> dict:
    """Approve a pending trade and execute it through the broker."""
    ok = approve_pending_trade(trade_id)
    if not ok:
        raise HTTPException(
            status_code=404,
            detail=f"Trade {trade_id} not found or not in pending state",
        )

    result = execute_approved_trade(trade_id)
    return {
        "success": result.success,
        "order": asdict(result),
    }


# ---------------------------------------------------------------------------
# POST /api/reject/{trade_id}
# ---------------------------------------------------------------------------


@app.post("/api/reject/{trade_id}")
def api_reject(trade_id: int, body: RejectBody | None = None) -> dict:
    """Reject a pending trade with an optional reason."""
    reason = body.reason if body else "No reason provided"
    ok = reject_pending_trade(trade_id, reason)
    if not ok:
        raise HTTPException(
            status_code=404,
            detail=f"Trade {trade_id} not found or not in pending state",
        )
    return {"success": True}


# ---------------------------------------------------------------------------
# GET /api/positions
# ---------------------------------------------------------------------------


@app.get("/api/positions")
def api_positions() -> dict:
    """Return all currently open positions."""
    positions = get_open_positions()
    return {"positions": positions}


# ---------------------------------------------------------------------------
# GET /api/history
# ---------------------------------------------------------------------------


@app.get("/api/history")
def api_history(
    ticker: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    """Return trade history, optionally filtered by ticker."""
    trades = get_trade_history(ticker=ticker, limit=limit)
    return {"trades": trades}


# ---------------------------------------------------------------------------
# GET /api/health
# ---------------------------------------------------------------------------


@app.get("/api/health")
def api_health() -> dict:
    """Return system health status and configuration flags."""
    cfg = load_config()
    health = get_latest_health_check()

    return {
        "auto_trade": cfg["dashboard"]["auto_trade"],
        "broker": cfg["execution"]["broker"],
        "paper_mode": cfg["execution"].get("paper", True),
        "latest_check": health,
    }


# ---------------------------------------------------------------------------
# POST /api/health/reset-kill-switch
# ---------------------------------------------------------------------------


@app.post("/api/health/reset-kill-switch")
def api_reset_kill_switch(body: KillSwitchResetBody) -> dict:
    """Reset the kill switch. Requires confirmed=true in the request body."""
    ok = reset_kill_switch(confirmed=body.confirmed)
    if not ok:
        raise HTTPException(
            status_code=400,
            detail="Kill switch reset requires confirmed=true",
        )
    return {"success": True, "message": "Kill switch has been reset"}


# ---------------------------------------------------------------------------
# GET /api/costs
# ---------------------------------------------------------------------------


@app.get("/api/costs")
def api_costs() -> dict:
    """Return API spend summary: today, this week, all-time."""
    cfg = load_config()
    summary = get_cost_summary()
    summary["max_daily_usd"] = cfg["alerts"]["max_daily_api_cost_usd"]
    return summary


# ---------------------------------------------------------------------------
# POST /api/telegram/test
# ---------------------------------------------------------------------------


@app.post("/api/telegram/test")
def api_telegram_test() -> dict:
    """Send a test Telegram alert to verify bot configuration."""
    from utils.telegram_bot import send_alert
    ok = send_alert("Telegram alerts are working correctly", level="INFO")
    msg = (
        "Alert sent successfully"
        if ok
        else "Alert failed — check TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env"
    )
    return {"success": ok, "message": msg}


# ---------------------------------------------------------------------------
# GET / — serve frontend
# ---------------------------------------------------------------------------

_STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", response_class=HTMLResponse)
def root() -> str:
    """Serve the dashboard frontend HTML file."""
    index = _STATIC_DIR / "index.html"
    return index.read_text(encoding="utf-8")


app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    cfg = load_config()
    host = cfg["dashboard"]["host"]
    port = cfg["dashboard"]["port"]
    uvicorn.run(app, host=host, port=port)
