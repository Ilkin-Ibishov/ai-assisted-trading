"""
executor.py — Ties the broker abstraction to the pending trades lifecycle.

This is the ONLY file the orchestrator and dashboard should call for trade
execution.  Callers never import broker classes directly and never import
alpaca-py.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config
from utils.telegram_bot import send_alert
from db.db import (
    expire_stale_pending_trades,
    get_pending_trade_by_id,
    insert_pending_trade,
    open_trade,
    approve_pending_trade as db_approve,
    get_open_positions as db_get_open_positions,
)
from execution.base_broker import OrderResult
from execution.broker_factory import get_broker

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Submit for approval
# ---------------------------------------------------------------------------


def submit_for_approval(
    ticker: str,
    direction: str,
    suggested_shares: int,
    suggested_price: float,
    conviction: int,
    confidence: float,
    primary_reason: str,
    hold_days: int,
    trader_decision_id: int,
    stop_price: float | None = None,
) -> int:
    """Queue a trade for manual approval via the dashboard.

    Computes ``expires_at`` from config's ``execution.approval_window_minutes``
    and inserts into the pending_trades table.

    Args:
        stop_price: ATR-based stop price from risk_manager. Stored in the
            pending_trades row and used by execute_approved_trade() when the
            trade is approved.

    Returns:
        The pending_trade row id.
    """
    cfg = load_config()
    window = cfg.get("execution", {}).get("approval_window_minutes", 30)
    expires_at = (
        datetime.now(timezone.utc) + timedelta(minutes=window)
    ).isoformat()

    trade_id = insert_pending_trade(
        ticker=ticker,
        direction=direction,
        suggested_shares=suggested_shares,
        suggested_price=suggested_price,
        conviction=conviction,
        confidence=confidence,
        primary_reason=primary_reason,
        hold_days=hold_days,
        trader_decision_id=trader_decision_id,
        expires_at=expires_at,
        stop_price=stop_price,
    )
    log.info(
        "Pending trade queued: %s %s, expires %s",
        direction, ticker, expires_at,
    )
    send_alert(
        f"Trade queued for approval\n"
        f"{direction} {ticker} ({suggested_shares} shares @ ~${suggested_price:.2f})\n"
        f"Conviction: {conviction}/10 — expires in {window} min",
        level="INFO",
    )
    return trade_id


# ---------------------------------------------------------------------------
# Execute approved trade
# ---------------------------------------------------------------------------


def execute_approved_trade(pending_trade_id: int) -> OrderResult:
    """Execute a previously-approved pending trade through the broker.

    Runs 5 safety checks in order before placing the order:
        1. Trade exists and is in 'approved' state
        2. Trade has not expired
        3. Kill switch is not active
        4. Market is open
        5. No duplicate position in same direction
    """
    trade = get_pending_trade_by_id(pending_trade_id)
    if trade is None or trade.get("status") != "approved":
        return OrderResult(
            success=False, order_id=None, filled_price=None,
            shares=None, error="Trade not in approved state",
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    if trade["expires_at"] <= now_iso:
        expire_stale_pending_trades()
        return OrderResult(
            success=False, order_id=None, filled_price=None,
            shares=None, error="Trade expired",
        )

    if _is_kill_switch_active():
        return OrderResult(
            success=False, order_id=None, filled_price=None,
            shares=None, error="Kill switch active",
        )

    broker = get_broker()

    if not broker.is_market_open():
        return OrderResult(
            success=False, order_id=None, filled_price=None,
            shares=None, error="Market is closed",
        )

    direction_to_side = {"BUY": "long", "SELL": "short"}
    expected_side = direction_to_side.get(trade["direction"], "long")
    broker_positions = broker.get_open_positions()
    for pos in broker_positions:
        if pos["ticker"] == trade["ticker"] and pos["side"] == expected_side:
            return OrderResult(
                success=False, order_id=None, filled_price=None,
                shares=None, error="Position already open",
            )

    side = "buy" if trade["direction"] == "BUY" else "sell"
    result = broker.place_market_order(
        trade["ticker"], trade["suggested_shares"], side,
    )

    if result.success and result.filled_price is None:
        log.warning(
            "Order %s accepted but not filled yet — skipping open_trade (no fill price)",
            result.order_id,
        )
        send_alert(
            f"Trade not recorded (no fill)\n"
            f"{trade['direction']} {trade['ticker']}: order {result.order_id}",
            level="WARNING",
        )
        return OrderResult(
            success=False,
            order_id=result.order_id,
            filled_price=None,
            shares=result.shares,
            error="Order submitted but not filled yet (no fill price)",
        )

    if result.success:
        cfg = load_config()
        entry_price = result.filled_price or trade["suggested_price"]
        stop_price = trade.get("stop_price")
        if stop_price is None:
            log.warning(
                "No ATR stop stored for %s — falling back to fixed pct",
                trade["ticker"],
            )
            stop_loss_pct = cfg["risk"]["stop_loss_pct"]
            if side == "buy":
                stop_price = round(entry_price * (1 - stop_loss_pct), 2)
            else:
                stop_price = round(entry_price * (1 + stop_loss_pct), 2)

        open_trade(
            ticker=trade["ticker"],
            direction=trade["direction"],
            entry_price=entry_price,
            shares=result.shares or trade["suggested_shares"],
            hold_days_target=trade["hold_days"] or 5,
            stop_price=stop_price,
            trader_decision_id=trade["trader_decision_id"] or 0,
            alpaca_order_id=result.order_id or "",
        )
        log.info(
            "Trade executed: %s %s %d shares (order %s)",
            trade["direction"], trade["ticker"],
            result.shares or trade["suggested_shares"], result.order_id,
        )
        send_alert(
            f"TRADE EXECUTED\n"
            f"{trade['direction']} {result.shares or trade['suggested_shares']} "
            f"{trade['ticker']} @ ${entry_price:.2f}\n"
            f"Stop-loss: ${stop_price:.2f}  Hold: {trade.get('hold_days', 5)}d",
            level="TRADE",
        )
    else:
        log.warning(
            "Trade execution failed for %s %s: %s",
            trade["direction"], trade["ticker"], result.error,
        )
        send_alert(
            f"Trade execution failed\n"
            f"{trade['direction']} {trade['ticker']}: {result.error}",
            level="WARNING",
        )

    return result


# ---------------------------------------------------------------------------
# Auto-trade (bypasses pending_trades table)
# ---------------------------------------------------------------------------


def execute_auto_trade(
    ticker: str,
    direction: str,
    shares: int,
    price: float,
    conviction: int,
    confidence: float,
    primary_reason: str,
    hold_days: int,
    trader_decision_id: int,
    stop_price: float | None = None,
) -> OrderResult:
    """Execute a trade immediately when auto_trade is enabled.

    Runs the same 5 safety checks as execute_approved_trade but skips the
    pending_trades table entirely.

    Args:
        stop_price: ATR-based stop price from risk_manager.evaluate_trade().
            When provided, used directly for open_trade(). Falls back to
            fixed stop_loss_pct from config only if None (e.g. ATR unavailable).
    """
    if _is_kill_switch_active():
        return OrderResult(
            success=False, order_id=None, filled_price=None,
            shares=None, error="Kill switch active",
        )

    broker = get_broker()

    if not broker.is_market_open():
        return OrderResult(
            success=False, order_id=None, filled_price=None,
            shares=None, error="Market is closed",
        )

    direction_to_side = {"BUY": "long", "SELL": "short"}
    expected_side = direction_to_side.get(direction, "long")
    broker_positions = broker.get_open_positions()
    for pos in broker_positions:
        if pos["ticker"] == ticker and pos["side"] == expected_side:
            return OrderResult(
                success=False, order_id=None, filled_price=None,
                shares=None, error="Position already open",
            )

    side = "buy" if direction == "BUY" else "sell"
    result = broker.place_market_order(ticker, shares, side)

    if result.success and result.filled_price is None:
        log.warning(
            "Auto-trade order %s accepted but not filled yet — skipping open_trade",
            result.order_id,
        )
        send_alert(
            f"Auto-trade not recorded (no fill)\n{direction} {ticker}: order {result.order_id}",
            level="WARNING",
        )
        return OrderResult(
            success=False,
            order_id=result.order_id,
            filled_price=None,
            shares=result.shares,
            error="Order submitted but not filled yet (no fill price)",
        )

    if result.success:
        cfg = load_config()
        entry_price = result.filled_price or price
        if stop_price is None:
            # Fallback: ATR unavailable — use fixed pct from config
            stop_loss_pct = cfg["risk"]["stop_loss_pct"]
            if side == "buy":
                stop_price = round(entry_price * (1 - stop_loss_pct), 2)
            else:
                stop_price = round(entry_price * (1 + stop_loss_pct), 2)

        open_trade(
            ticker=ticker,
            direction=direction,
            entry_price=entry_price,
            shares=result.shares or shares,
            hold_days_target=hold_days,
            stop_price=stop_price,
            trader_decision_id=trader_decision_id,
            alpaca_order_id=result.order_id or "",
        )
        log.info(
            "Auto-trade executed: %s %s %d shares (order %s)",
            direction, ticker, result.shares or shares, result.order_id,
        )
        send_alert(
            f"TRADE EXECUTED\n"
            f"{direction} {result.shares or shares} {ticker} @ ${entry_price:.2f}\n"
            f"Stop-loss: ${stop_price:.2f}  Hold: {hold_days}d",
            level="TRADE",
        )

    return result


def execute_exit(
    ticker: str,
    entry_direction: str,
    shares: int,
) -> OrderResult:
    """Close an existing position with a market order.

    Unlike execute_auto_trade this never records a new trade (the caller closes
    the existing one with close_trade) and is NOT blocked by the kill switch:
    reducing risk must always be possible.
    """
    broker = get_broker()
    if not broker.is_market_open():
        return OrderResult(
            success=False, order_id=None, filled_price=None,
            shares=None, error="Market is closed",
        )
    side = "sell" if entry_direction == "BUY" else "buy"
    return broker.place_market_order(ticker, shares, side)


# ---------------------------------------------------------------------------
# Price queries
# ---------------------------------------------------------------------------


def get_current_prices(tickers: list[str]) -> dict[str, float]:
    """Fetch current prices for a list of tickers via the broker.

    Returns a dict of ticker → price.  Tickers that fail are excluded.
    """
    broker = get_broker()
    prices: dict[str, float] = {}
    for ticker in tickers:
        price = broker.get_current_price(ticker)
        if price is not None:
            prices[ticker] = price
    return prices


# ---------------------------------------------------------------------------
# Paper balance hook
# ---------------------------------------------------------------------------


def get_paper_balance() -> float | None:
    """Fetch current portfolio value from the paper broker.

    Used by the live orchestrator at startup to initialise portfolio capital
    from the actual paper account balance rather than a hardcoded config value.
    The backtester uses its own internal capital tracking and never calls this.

    Returns:
        Current account value in USD, or None if the broker is unavailable
        (caller should fall back to config default in that case).
    """
    try:
        broker = get_broker()
        val = broker.get_account_value()
        if val is None:
            log.warning("Could not fetch paper balance — using config default")
        return val
    except Exception as exc:
        log.warning("get_paper_balance failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _is_kill_switch_active() -> bool:
    """Check the most recent system_health row for kill switch status."""
    try:
        import sqlite3
        from db.db import _connect
        conn = _connect()
        row = conn.execute(
            "SELECT kill_switch_on FROM system_health ORDER BY id DESC LIMIT 1"
        ).fetchone()
        conn.close()
        if row and row["kill_switch_on"]:
            return True
        return False
    except Exception:
        return False
