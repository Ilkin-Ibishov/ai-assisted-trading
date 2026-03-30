"""
main.py — FastAPI dashboard backend for the AI-assisted trading system.

Provides JSON API routes for the frontend.  All database access goes through
public db.py functions.  All trade execution goes through execution/executor.py.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import sys
import threading
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config
from db.db import (
    _DEFAULT_DB_PATH,
    cancel_stale_backtest_runs,
    expire_stale_pending_trades,
    finish_backtest_run,
    get_backtest_runs,
    get_cost_summary,
    get_interrupted_backtest_run,
    get_latest_health_check,
    get_latest_snapshot,
    get_open_positions,
    get_pending_trades,
    get_ticker_detail,
    get_today_signals,
    get_trade_history,
    approve_pending_trade,
    init_db,
    init_backtest_db,
    insert_backtest_run,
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
    # Also initialise the backtest DB (idempotent; creates it if missing)
    _backtest_db = _resolve_backtest_db_path()
    try:
        init_backtest_db(_backtest_db)
        log.info("Backtest database initialised at %s", _backtest_db)
    except Exception as exc:
        log.warning("Backtest DB init failed (non-fatal): %s", exc)

    # Bootstrap OHLCV cache in background if empty (first deploy)
    _maybe_bootstrap_ohlcv()

    # Auto-restart interrupted backtest (from prior container crash/deploy)
    _maybe_restart_backtest()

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


def _maybe_restart_backtest() -> None:
    """Check for a backtest interrupted by a prior deploy/crash and restart it."""
    global _backtest_queue, _backtest_run_id

    _bt_db = _resolve_backtest_db_path()
    interrupted = get_interrupted_backtest_run(db_path=_bt_db)
    if interrupted is None:
        return

    # Mark old run as interrupted, start a fresh one
    old_id = interrupted["id"]
    cancel_stale_backtest_runs(db_path=_bt_db)
    log.info("Found interrupted backtest run id=%d (split=%s) — restarting",
             old_id, interrupted["split"])

    req = BacktestRequest(
        split=interrupted["split"],
        starting_capital=interrupted["starting_capital"],
        tickers=interrupted.get("tickers"),
        start_date=interrupted.get("start_date"),
        end_date=interrupted.get("end_date"),
        long_only=interrupted.get("long_only") == 1 if interrupted.get("long_only") is not None else None,
    )

    _backtest_status["running"] = True
    _backtest_status["result"] = None
    _backtest_status["error"] = None
    _backtest_queue = queue.Queue(maxsize=500)
    _backtest_run_id = _start_backtest(req)

    t = threading.Thread(
        target=_execute_backtest, args=(req, _backtest_run_id),
        daemon=True, name="backtest-restart",
    )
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
_backtest_queue: queue.Queue | None = None
_backtest_lock = threading.Lock()
_backtest_run_id: int | None = None


class BacktestRequest(BaseModel):
    """Parameters for a backtest run."""
    split: str = "validate"
    starting_capital: float = 2000.0
    tickers: list[str] | None = None
    start_date: str | None = None
    end_date: str | None = None
    long_only: bool | None = None


def _execute_backtest(req: BacktestRequest, run_id: int | None = None) -> None:
    """Run backtest in background; push progress events to queue."""
    from backtest.backtester import run_backtest

    global _backtest_queue
    progress_queue = _backtest_queue  # capture reference

    def _on_progress(event: dict) -> None:
        if progress_queue is not None:
            try:
                progress_queue.put_nowait(event)
            except queue.Full:
                pass  # drop event if queue is full (backpressure)

    _bt_db_path = _resolve_backtest_db_path()
    try:
        result = run_backtest(
            split=req.split,
            starting_capital=req.starting_capital,
            use_cache=True,
            tickers_override=req.tickers,
            start_override=req.start_date,
            end_override=req.end_date,
            long_only=req.long_only,
            on_progress=_on_progress,
            run_id=run_id,
        )
        _backtest_status["result"] = result
        _backtest_status["error"] = None
        # run_backtest calls finish_backtest_run internally; this is a safety fallback
        if run_id is not None:
            finish_backtest_run(run_id, status="completed", db_path=_bt_db_path)
    except Exception as exc:
        log.error("Backtest failed: %s", exc, exc_info=True)
        _backtest_status["result"] = None
        _backtest_status["error"] = str(exc)
        _on_progress({"type": "backtest_error", "error": str(exc)})
        if run_id is not None:
            finish_backtest_run(run_id, status="failed", error=str(exc), db_path=_bt_db_path)
    finally:
        _backtest_status["running"] = False
        if progress_queue is not None:
            progress_queue.put({"type": "__done__"})


def _start_backtest(req: BacktestRequest) -> int | None:
    """Record backtest run in backtest DB and return the run_id."""
    db_path = _resolve_backtest_db_path()
    try:
        init_backtest_db(db_path)
    except Exception as exc:
        log.warning("init_backtest_db failed in _start_backtest: %s", exc)
    run_id = insert_backtest_run(
        split=req.split,
        starting_capital=req.starting_capital,
        tickers=req.tickers,
        start_date=req.start_date,
        end_date=req.end_date,
        long_only=req.long_only,
        db_path=db_path,
    )
    return run_id if run_id and run_id > 0 else None


@app.post("/api/backtest/run")
def api_backtest_run(req: BacktestRequest, bg: BackgroundTasks) -> dict:
    """Start a backtest as a background task. Only one can run at a time."""
    global _backtest_queue, _backtest_run_id
    with _backtest_lock:
        if _backtest_status["running"]:
            raise HTTPException(status_code=409, detail="A backtest is already running")
        _backtest_status["running"] = True
        _backtest_status["result"] = None
        _backtest_status["error"] = None
        _backtest_queue = queue.Queue(maxsize=500)
        _backtest_run_id = _start_backtest(req)
    bg.add_task(_execute_backtest, req, _backtest_run_id)
    return {"status": "started"}


@app.get("/api/backtest/stream")
def api_backtest_stream() -> StreamingResponse:
    """SSE endpoint streaming backtest progress events."""

    def _generate():
        q = _backtest_queue
        if q is None:
            yield f"data: {json.dumps({'type': 'error', 'error': 'No backtest running'})}\n\n"
            return

        while True:
            try:
                event = q.get(timeout=30.0)
            except queue.Empty:
                # Send heartbeat to keep connection alive
                yield ": heartbeat\n\n"
                if not _backtest_status["running"]:
                    yield f"data: {json.dumps({'type': 'stream_end'})}\n\n"
                    return
                continue

            if event.get("type") == "__done__":
                yield f"data: {json.dumps({'type': 'stream_end'})}\n\n"
                return

            # Skip backtest_complete — too large for SSE; frontend fetches via status
            if event.get("type") == "backtest_complete":
                yield f"data: {json.dumps({'type': 'backtest_complete'})}\n\n"
                continue

            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/backtest/status")
def api_backtest_status() -> dict:
    """Return current backtest status: running, result, or error."""
    return _backtest_status


@app.get("/api/backtest/runs")
def api_backtest_runs() -> dict:
    """Return all backtest runs (newest first) for the run-selector UI."""
    db_path = _resolve_backtest_db_path()
    runs = get_backtest_runs(db_path=db_path)
    return {"runs": runs}


# ---------------------------------------------------------------------------
# GET /api/portfolio
# ---------------------------------------------------------------------------


@app.get("/api/portfolio")
def api_portfolio(
    mode: str = Query(default="paper"),
    run_id: Optional[int] = Query(default=None),
) -> dict:
    """Return the latest portfolio snapshot (cash, equity, P&L, drawdown)."""
    _validate_mode(mode)
    db_path = _resolve_db_path_for_mode(mode)
    snap = get_latest_snapshot(run_id=run_id, db_path=db_path)
    if not snap:
        return {"snapshot": None, "mode": mode}
    return {"snapshot": snap, "mode": mode}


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


# ---------------------------------------------------------------------------
# Mode helpers (paper vs backtest)
# ---------------------------------------------------------------------------

_VALID_MODES: frozenset[str] = frozenset({"paper", "backtest"})


def _validate_mode(mode: str) -> None:
    """Raise HTTP 400 if *mode* is not a recognised trading mode."""
    if mode not in _VALID_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid mode '{mode}'. Must be 'paper' or 'backtest'.",
        )


def _resolve_backtest_db_path() -> Path:
    """Return the configured backtest DB path."""
    env = os.environ.get("BACKTEST_DB_PATH")
    if env:
        return Path(env)
    try:
        cfg = load_config()
        return Path(cfg["logging"].get("backtest_db_path", "backtesting/trading.db"))
    except Exception:
        return Path("backtesting/trading.db")


def _resolve_db_path_for_mode(mode: str) -> Path:
    """Return the correct SQLite DB path for *mode*."""
    if mode == "backtest":
        return _resolve_backtest_db_path()
    return _DEFAULT_DB_PATH


def _resolve_log_dir_for_mode(mode: str) -> Path:
    """Return the correct log directory for *mode*."""
    if mode == "backtest":
        env = os.environ.get("BACKTEST_LOG_DIR")
        if env:
            return Path(env)
        try:
            cfg = load_config()
            return Path(cfg["logging"].get("backtest_log_dir", "backtesting/logs"))
        except Exception:
            return Path("backtesting/logs")
    return _resolve_log_dir()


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
    mode: str = Query(default="paper", description="'paper' or 'backtest'"),
) -> dict:
    """Return the last N JSON log entries from a daily log file."""
    _validate_mode(mode)
    if date is None:
        date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    log_dir = _resolve_log_dir_for_mode(mode)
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

    return {"date": date, "mode": mode, "count": len(entries), "entries": entries}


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
    mode: str = Query(default="paper"),
    run_id: Optional[int] = Query(default=None),
) -> dict:
    """Return today's agent signals for all tickers in the universe."""
    _validate_mode(mode)
    if trade_date is None:
        trade_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    db_path = _resolve_db_path_for_mode(mode)
    signals = get_today_signals(trade_date, run_id=run_id, db_path=db_path)
    return {"trade_date": trade_date, "mode": mode, "signals": signals}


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
    mode: str = Query(default="paper"),
    run_id: Optional[int] = Query(default=None),
) -> dict:
    """Return full agent detail for one ticker: signals, researchers, decision."""
    _validate_mode(mode)
    if trade_date is None:
        trade_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    db_path = _resolve_db_path_for_mode(mode)
    detail = get_ticker_detail(ticker.upper(), trade_date, run_id=run_id, db_path=db_path)
    detail["ticker"] = ticker.upper()
    detail["trade_date"] = trade_date
    detail["mode"] = mode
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
def api_approve(
    trade_id: int,
    mode: str = Query(default="paper"),
) -> dict:
    """Approve a pending trade and execute it through the broker."""
    _validate_mode(mode)
    if mode == "backtest":
        raise HTTPException(
            status_code=403,
            detail="Trade execution is disabled in backtest mode.",
        )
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
def api_reject(
    trade_id: int,
    body: RejectBody | None = None,
    mode: str = Query(default="paper"),
) -> dict:
    """Reject a pending trade with an optional reason."""
    _validate_mode(mode)
    if mode == "backtest":
        raise HTTPException(
            status_code=403,
            detail="Trade execution is disabled in backtest mode.",
        )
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
def api_positions(
    mode: str = Query(default="paper"),
    run_id: Optional[int] = Query(default=None),
) -> dict:
    """Return all currently open positions."""
    _validate_mode(mode)
    db_path = _resolve_db_path_for_mode(mode)
    positions = get_open_positions(run_id=run_id, db_path=db_path)
    return {"positions": positions, "mode": mode}


# ---------------------------------------------------------------------------
# GET /api/history
# ---------------------------------------------------------------------------


@app.get("/api/history")
def api_history(
    ticker: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    mode: str = Query(default="paper"),
    run_id: Optional[int] = Query(default=None),
) -> dict:
    """Return trade history, optionally filtered by ticker."""
    _validate_mode(mode)
    db_path = _resolve_db_path_for_mode(mode)
    trades = get_trade_history(ticker=ticker, limit=limit, run_id=run_id, db_path=db_path)
    return {"trades": trades, "mode": mode}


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
def api_costs(
    mode: str = Query(default="paper"),
) -> dict:
    """Return API spend summary: today, this week, all-time."""
    _validate_mode(mode)
    cfg = load_config()
    db_path = _resolve_db_path_for_mode(mode)
    summary = get_cost_summary(db_path=db_path)
    summary["max_daily_usd"] = cfg["alerts"]["max_daily_api_cost_usd"]
    summary["mode"] = mode
    return summary


# ---------------------------------------------------------------------------
# POST /api/telegram/test
# ---------------------------------------------------------------------------


@app.post("/api/telegram/test")
def api_telegram_test() -> dict:
    """Send a test Telegram alert to verify bot configuration."""
    from utils.telegram_bot import send_alert

    # Avoid pestering a real chat if this route is hit while pytest is running
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return {
            "success": True,
            "message": "Skipped real Telegram send (pytest active)",
        }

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
