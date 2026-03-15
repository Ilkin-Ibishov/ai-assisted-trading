"""
main.py — FastAPI dashboard backend for the AI-assisted trading system.

Provides JSON API routes for the frontend.  All database access goes through
public db.py functions.  All trade execution goes through execution/executor.py.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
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
    get_open_positions,
    get_pending_trades,
    get_ticker_detail,
    get_today_signals,
    get_trade_history,
    approve_pending_trade,
    reject_pending_trade,
)
from execution.executor import execute_approved_trade
from risk.risk_manager import check_kill_switch, reset_kill_switch

log = logging.getLogger(__name__)

app = FastAPI(title="AI Trading Dashboard", version="0.1.0")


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
