"""
db.py — SQLite helper module for the AI-assisted trading system.

Provides insert/query functions for all tables defined in db/schema.sql.
Every public function wraps its body in try/except so no unhandled
exceptions propagate to callers.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

_DEFAULT_DB_PATH = Path(os.environ.get("DB_PATH", "db/trading.db"))
_SCHEMA_PATH = Path(__file__).parent / "schema.sql"

# ---------------------------------------------------------------------------
# Cost estimation — list prices per 1K tokens (verified Dec 2026:
# Haiku 4.5 $1/$5, Sonnet 4.6 $3/$15, Gemini 2.5 Flash $0.30/$2.50 per 1M)
# ---------------------------------------------------------------------------

COST_PER_1K_INPUT: dict[str, float] = {
    "claude-haiku-4-5-20251001": 0.001,
    "claude-sonnet-4-6": 0.003,
    "gemini-1.5-flash": 0.0,
    "gemini-1.5-pro": 0.0,
    "gemini-2.0-flash": 0.0,
    "gemini-2.5-flash": 0.0003,
    "gemini-2.5-pro": 0.00125,
}

COST_PER_1K_OUTPUT: dict[str, float] = {
    "claude-haiku-4-5-20251001": 0.005,
    "claude-sonnet-4-6": 0.015,
    "gemini-1.5-flash": 0.0,
    "gemini-1.5-pro": 0.0,
    "gemini-2.0-flash": 0.0,
    "gemini-2.5-flash": 0.0025,
    "gemini-2.5-pro": 0.01000,
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Return estimated USD cost for an LLM call.

    Falls back to the most expensive known model if *model* is not in the
    pricing table, and logs a warning.
    """
    if model not in COST_PER_1K_INPUT:
        log.warning("Unknown model '%s' for cost estimation — using sonnet pricing", model)
        model = "claude-sonnet-4-6"
    return (
        input_tokens / 1000 * COST_PER_1K_INPUT[model]
        + output_tokens / 1000 * COST_PER_1K_OUTPUT[model]
    )


# ---------------------------------------------------------------------------
# Connection helper
# ---------------------------------------------------------------------------

import time
from functools import wraps
from typing import Callable, Any

def _with_retry(max_retries: int = 5, base_delay: float = 0.5) -> Callable:
    """Decorator to retry SQLite operations if the database is locked."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except sqlite3.OperationalError as exc:
                    if "database is locked" in str(exc).lower():
                        if attempt == max_retries - 1:
                            log.error("%s failed after %d retries: database is locked", func.__name__, max_retries)
                            # Return -1 for insert methods, None for others
                            return -1 if func.__name__.startswith(('insert_', 'open_')) else None
                        sleep_time = base_delay * (2 ** attempt)
                        log.debug("Database locked in %s, retrying %d/%d in %.1fs", func.__name__, attempt + 1, max_retries, sleep_time)
                        time.sleep(sleep_time)
                    else:
                        raise
            return -1 if func.__name__.startswith(('insert_', 'open_')) else None
        return wrapper
    return decorator


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with row-factory set to sqlite3.Row."""
    path = db_path or _DEFAULT_DB_PATH
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;") 
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def _utcnow() -> str:
    """ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Initialisation
# ---------------------------------------------------------------------------

def _apply_migrations(conn: sqlite3.Connection, migrations: list[str]) -> None:
    """Apply a list of ALTER TABLE statements, ignoring 'duplicate column' errors."""
    for sql in migrations:
        try:
            conn.execute(sql)
            conn.commit()
        except sqlite3.OperationalError:
            pass  # column already exists — safe to ignore


def init_db(db_path: Path | None = None) -> None:
    """Create all tables if they do not already exist.

    Safe to call on every application startup.  Also applies any
    pending column-level migrations (e.g. adding ``parse_failed``).
    """
    path = db_path or _DEFAULT_DB_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        schema_sql = _SCHEMA_PATH.read_text(encoding="utf-8")
        conn = _connect(path)
        conn.executescript(schema_sql)

        # ----- Column migrations (safe on fresh + existing DBs) -----
        _apply_migrations(conn, [
            "ALTER TABLE agent_calls ADD COLUMN parse_failed INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE portfolio_snapshots ADD COLUMN starting_capital REAL",
            "ALTER TABLE portfolio_snapshots ADD COLUMN realized_pnl REAL",
            "ALTER TABLE portfolio_snapshots ADD COLUMN unrealized_pnl REAL",
            "ALTER TABLE portfolio_snapshots ADD COLUMN commission_paid REAL",
            "ALTER TABLE pending_trades ADD COLUMN stop_price REAL",
        ])

        conn.close()
        log.info("Database initialised at %s", path)
    except (sqlite3.Error, OSError) as exc:
        log.error("Failed to initialise database at %s: %s", path, exc)


def init_backtest_db(db_path: Path) -> None:
    """Initialise the backtest-specific SQLite database.

    Calls :func:`init_db` to create the standard schema, then applies
    backtest-only column migrations that add ``backtest_run_id`` FK columns
    to every table that needs per-run isolation.  Safe to call on every
    backtest startup — all ALTER TABLE statements are idempotent.
    """
    init_db(db_path)
    try:
        conn = _connect(db_path)
        _apply_migrations(conn, [
            "ALTER TABLE agent_calls        ADD COLUMN backtest_run_id INTEGER REFERENCES backtest_runs(id)",
            "ALTER TABLE agent_signals      ADD COLUMN backtest_run_id INTEGER REFERENCES backtest_runs(id)",
            "ALTER TABLE researcher_outputs ADD COLUMN backtest_run_id INTEGER REFERENCES backtest_runs(id)",
            "ALTER TABLE trader_decisions   ADD COLUMN backtest_run_id INTEGER REFERENCES backtest_runs(id)",
            "ALTER TABLE trades             ADD COLUMN backtest_run_id INTEGER REFERENCES backtest_runs(id)",
            "ALTER TABLE positions          ADD COLUMN backtest_run_id INTEGER REFERENCES backtest_runs(id)",
            "ALTER TABLE portfolio_snapshots ADD COLUMN backtest_run_id INTEGER REFERENCES backtest_runs(id)",
        ])
        conn.close()
        log.info("Backtest database initialised at %s", db_path)
    except (sqlite3.Error, OSError) as exc:
        log.error("Failed to initialise backtest database at %s: %s", db_path, exc)


# ---------------------------------------------------------------------------
# Insert helpers
# ---------------------------------------------------------------------------

@_with_retry(max_retries=5, base_delay=0.5)
def insert_agent_call(
    agent: str,
    model: str,
    prompt_version: str,
    ticker: str,
    trade_date: str,
    input_tokens: int,
    output_tokens: int,
    latency_ms: int,
    cost_usd: float,
    raw_prompt: str,
    raw_response: str,
    parsed_output: str,
    *,
    parse_failed: bool = False,
    backtest_run_id: int | None = None,
    db_path: Path | None = None,
) -> int:
    """Insert a row into agent_calls and return the new row id."""
    try:
        conn = _connect(db_path)
        base_vals = (
            _utcnow(), agent, model, prompt_version, ticker, trade_date,
            int(input_tokens) if input_tokens is not None else None,
            int(output_tokens) if output_tokens is not None else None,
            int(latency_ms) if latency_ms is not None else None,
            float(cost_usd) if cost_usd is not None else None,
            str(raw_prompt) if raw_prompt is not None else None,
            str(raw_response) if raw_response is not None else None,
            str(parsed_output) if parsed_output is not None else None,
            1 if parse_failed else 0,
        )
        if backtest_run_id is not None:
            cur = conn.execute(
                """INSERT INTO agent_calls
                   (ts, agent, model, prompt_version, ticker, trade_date,
                    input_tokens, output_tokens, latency_ms, cost_usd,
                    raw_prompt, raw_response, parsed_output, parse_failed, backtest_run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals + (backtest_run_id,),
            )
        else:
            cur = conn.execute(
                """INSERT INTO agent_calls
                   (ts, agent, model, prompt_version, ticker, trade_date,
                    input_tokens, output_tokens, latency_ms, cost_usd,
                    raw_prompt, raw_response, parsed_output, parse_failed)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals,
            )
        conn.commit()
        row_id = cur.lastrowid
        conn.close()
        return row_id  # type: ignore[return-value]
    except sqlite3.Error as exc:
        if "database is locked" in str(exc).lower():
            raise
        log.error("insert_agent_call failed: %s", exc)
        return -1


@_with_retry(max_retries=5, base_delay=0.5)
def update_agent_call_parse_status(
    agent_call_id: int,
    parse_failed: bool,
    *,
    db_path: Path | None = None,
) -> None:
    """Update the parse_failed flag on an existing agent_calls row.

    Called after ``_parse_json()`` determines whether the LLM response
    was parseable.  Allows the initial ``insert_agent_call`` to run
    before parsing, then retroactively record the outcome.
    """
    try:
        conn = _connect(db_path)
        conn.execute(
            "UPDATE agent_calls SET parse_failed = ? WHERE id = ?",
            (1 if parse_failed else 0, agent_call_id),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        if "database is locked" in str(exc).lower():
            raise
        log.error("update_agent_call_parse_status failed for id=%d: %s", agent_call_id, exc)


def get_parse_failure_rate(*, db_path: Path | None = None) -> dict:
    """Return parse-failure statistics across all agent_calls.

    Returns::

        {
            "total_calls":      int,
            "failed_calls":     int,
            "failure_rate_pct": float,
            "is_reliable":      bool,   # True if failure_rate < 2.0%
        }

    Used after each backtest run to verify result integrity.
    """
    zeros: dict = {
        "total_calls": 0,
        "failed_calls": 0,
        "failure_rate_pct": 0.0,
        "is_reliable": True,
    }
    try:
        conn = _connect(db_path)
        row = conn.execute(
            """SELECT COUNT(*) AS total,
                      COALESCE(SUM(parse_failed), 0) AS failed
               FROM agent_calls""",
        ).fetchone()
        conn.close()

        total = row["total"]
        failed = row["failed"]

        if total == 0:
            return zeros

        rate = round(failed / total * 100, 2)
        return {
            "total_calls": total,
            "failed_calls": failed,
            "failure_rate_pct": rate,
            "is_reliable": rate < 2.0,
        }
    except sqlite3.Error as exc:
        log.error("get_parse_failure_rate failed: %s", exc)
        return zeros


@_with_retry(max_retries=5, base_delay=0.5)
def insert_agent_signal(
    agent: str,
    ticker: str,
    trade_date: str,
    signal: int,
    confidence: float,
    summary: str,
    key_fact: str,
    reasoning: str,
    prompt_version: str,
    agent_call_id: int,
    *,
    backtest_run_id: int | None = None,
    db_path: Path | None = None,
) -> int:
    """Insert a row into agent_signals and return the new row id."""
    try:
        conn = _connect(db_path)
        base_vals = (
            _utcnow(), agent, ticker, trade_date, int(signal), float(confidence),
            str(summary) if summary is not None else None,
            str(key_fact) if key_fact is not None else None,
            str(reasoning) if reasoning is not None else None,
            prompt_version, agent_call_id,
        )
        if backtest_run_id is not None:
            cur = conn.execute(
                """INSERT INTO agent_signals
                   (ts, agent, ticker, trade_date, signal, confidence,
                    summary, key_fact, reasoning, prompt_version, agent_call_id, backtest_run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals + (backtest_run_id,),
            )
        else:
            cur = conn.execute(
                """INSERT INTO agent_signals
                   (ts, agent, ticker, trade_date, signal, confidence,
                    summary, key_fact, reasoning, prompt_version, agent_call_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals,
            )
        conn.commit()
        row_id = cur.lastrowid
        conn.close()
        return row_id  # type: ignore[return-value]
    except sqlite3.Error as exc:
        if "database is locked" in str(exc).lower():
            raise
        log.error("insert_agent_signal failed: %s", exc)
        return -1


@_with_retry(max_retries=5, base_delay=0.5)
def insert_researcher_output(
    side: str,
    ticker: str,
    trade_date: str,
    conviction: int,
    thesis: str,
    reasoning: str,
    key_catalyst: str,
    rebuttal: str,
    suggested_hold_days: int,
    prompt_version: str,
    agent_call_id: int,
    *,
    backtest_run_id: int | None = None,
    db_path: Path | None = None,
) -> int:
    """Insert a row into researcher_outputs and return the new row id."""
    try:
        conn = _connect(db_path)
        base_vals = (
            _utcnow(), side, ticker, trade_date, int(conviction),
            str(thesis) if thesis is not None else None,
            str(reasoning) if reasoning is not None else None,
            str(key_catalyst) if key_catalyst is not None else None,
            str(rebuttal) if rebuttal is not None else None,
            int(suggested_hold_days),
            prompt_version, agent_call_id,
        )
        if backtest_run_id is not None:
            cur = conn.execute(
                """INSERT INTO researcher_outputs
                   (ts, side, ticker, trade_date, conviction, thesis,
                    reasoning, key_catalyst, rebuttal, suggested_hold_days,
                    prompt_version, agent_call_id, backtest_run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals + (backtest_run_id,),
            )
        else:
            cur = conn.execute(
                """INSERT INTO researcher_outputs
                   (ts, side, ticker, trade_date, conviction, thesis,
                    reasoning, key_catalyst, rebuttal, suggested_hold_days,
                    prompt_version, agent_call_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals,
            )
        conn.commit()
        row_id = cur.lastrowid
        conn.close()
        return row_id  # type: ignore[return-value]
    except sqlite3.Error as exc:
        if "database is locked" in str(exc).lower():
            raise
        log.error("insert_researcher_output failed: %s", exc)
        return -1


@_with_retry(max_retries=5, base_delay=0.5)
def insert_trader_decision(
    ticker: str,
    trade_date: str,
    decision: str,
    confidence: float,
    primary_reason: str,
    hold_days: int,
    reasoning: str,
    market_regime: str,
    bull_conviction: int,
    bear_conviction: int,
    prompt_version: str,
    agent_call_id: int,
    *,
    backtest_run_id: int | None = None,
    db_path: Path | None = None,
) -> int:
    """Insert a row into trader_decisions and return the new row id."""
    try:
        conn = _connect(db_path)
        base_vals = (
            _utcnow(), str(ticker), str(trade_date), str(decision), float(confidence),
            str(primary_reason) if primary_reason is not None else None,
            int(hold_days), str(reasoning) if reasoning is not None else None,
            str(market_regime), int(bull_conviction), int(bear_conviction),
            str(prompt_version), int(agent_call_id) if agent_call_id is not None else None,
        )
        if backtest_run_id is not None:
            cur = conn.execute(
                """INSERT INTO trader_decisions
                   (ts, ticker, trade_date, decision, confidence,
                    primary_reason, hold_days, reasoning, market_regime,
                    bull_conviction, bear_conviction, prompt_version, agent_call_id, backtest_run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals + (backtest_run_id,),
            )
        else:
            cur = conn.execute(
                """INSERT INTO trader_decisions
                   (ts, ticker, trade_date, decision, confidence,
                    primary_reason, hold_days, reasoning, market_regime,
                    bull_conviction, bear_conviction, prompt_version, agent_call_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals,
            )
        conn.commit()
        row_id = cur.lastrowid
        conn.close()
        return row_id  # type: ignore[return-value]
    except sqlite3.Error as exc:
        if "database is locked" in str(exc).lower():
            raise
        log.error("insert_trader_decision failed: %s", exc)
        return -1


# ---------------------------------------------------------------------------
# Trade lifecycle
# ---------------------------------------------------------------------------

def open_trade(
    ticker: str,
    direction: str,
    entry_price: float,
    shares: float,
    hold_days_target: int,
    stop_price: float,
    trader_decision_id: int,
    alpaca_order_id: str,
    *,
    backtest_run_id: int | None = None,
    db_path: Path | None = None,
) -> int:
    """Record a new trade and its corresponding open position.

    Inserts into both *trades* (status=OPEN) and *positions*.
    Returns the trade row id.
    """
    now = _utcnow()
    conn = None
    try:
        conn = _connect(db_path)
        trade_base = (ticker, direction, now, entry_price, shares, hold_days_target, trader_decision_id, alpaca_order_id)
        if backtest_run_id is not None:
            cur = conn.execute(
                """INSERT INTO trades
                   (ticker, direction, status, entry_ts, entry_price, shares,
                    hold_days_target, trader_decision_id, alpaca_order_id, backtest_run_id)
                   VALUES (?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?)""",
                trade_base + (backtest_run_id,),
            )
        else:
            cur = conn.execute(
                """INSERT INTO trades
                   (ticker, direction, status, entry_ts, entry_price, shares,
                    hold_days_target, trader_decision_id, alpaca_order_id)
                   VALUES (?, ?, 'OPEN', ?, ?, ?, ?, ?, ?)""",
                trade_base,
            )
        trade_id = cur.lastrowid

        target_exit_date = (
            datetime.now(timezone.utc) + timedelta(days=hold_days_target)
        ).strftime("%Y-%m-%d")

        pos_base = (ticker, now, entry_price, shares, stop_price, target_exit_date, trade_id)
        if backtest_run_id is not None:
            conn.execute(
                """INSERT OR REPLACE INTO positions
                   (ticker, entry_ts, entry_price, shares, stop_price,
                    target_exit_date, trade_id, backtest_run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                pos_base + (backtest_run_id,),
            )
        else:
            conn.execute(
                """INSERT OR REPLACE INTO positions
                   (ticker, entry_ts, entry_price, shares, stop_price,
                    target_exit_date, trade_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                pos_base,
            )
        conn.commit()
        conn.close()
        return trade_id  # type: ignore[return-value]
    except sqlite3.Error as exc:
        if conn is not None:
            conn.close()
        log.error("open_trade failed for %s: %s", ticker, exc)
        return -1


def close_trade(
    trade_id: int,
    exit_price: float,
    exit_reason: str,
    *,
    db_path: Path | None = None,
) -> None:
    """Close an open trade: compute PnL, update trades row, remove position."""
    now = _utcnow()
    try:
        conn = _connect(db_path)
        row = conn.execute(
            "SELECT ticker, direction, entry_price, shares FROM trades WHERE id = ?",
            (trade_id,),
        ).fetchone()

        if row is None:
            log.warning("close_trade: trade_id=%d not found", trade_id)
            conn.close()
            return

        entry_price = row["entry_price"]
        shares = row["shares"]
        direction = row["direction"]
        ticker = row["ticker"]

        if direction == "BUY":
            pnl_usd = (exit_price - entry_price) * shares
        else:
            pnl_usd = (entry_price - exit_price) * shares

        pnl_pct = pnl_usd / (entry_price * shares) if entry_price and shares else 0.0

        conn.execute(
            """UPDATE trades
               SET status = 'CLOSED', exit_ts = ?, exit_price = ?,
                   pnl_usd = ?, pnl_pct = ?, exit_reason = ?
               WHERE id = ?""",
            (now, exit_price, pnl_usd, pnl_pct, exit_reason, trade_id),
        )
        conn.execute("DELETE FROM positions WHERE trade_id = ?", (trade_id,))
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        log.error("close_trade failed for trade_id=%d: %s", trade_id, exc)


def update_position_stop(
    trade_id: int,
    stop_price: float,
    *,
    db_path: Path | None = None,
) -> bool:
    """Move the stop of an open position (e.g. breakeven ratchet). Return True on success."""
    try:
        conn = _connect(db_path)
        cur = conn.execute(
            "UPDATE positions SET stop_price = ? WHERE trade_id = ?",
            (stop_price, trade_id),
        )
        conn.commit()
        conn.close()
        return cur.rowcount > 0
    except sqlite3.Error as exc:
        log.error("update_position_stop failed for trade_id=%d: %s", trade_id, exc)
        return False


def get_trade(trade_id: int, *, db_path: Path | None = None) -> dict | None:
    """Return one trades row as a dict, or None."""
    try:
        conn = _connect(db_path)
        row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
        conn.close()
        return dict(row) if row is not None else None
    except sqlite3.Error as exc:
        log.error("get_trade failed for trade_id=%d: %s", trade_id, exc)
        return None


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------

def get_open_positions(
    *,
    run_id: int | None = None,
    db_path: Path | None = None,
) -> list[dict]:
    """Return all currently open positions as a list of dicts.

    When *run_id* is provided (backtest mode) only positions belonging to
    that backtest run are returned.
    """
    try:
        conn = _connect(db_path)
        if run_id is not None:
            rows = conn.execute(
                "SELECT * FROM positions WHERE backtest_run_id = ? ORDER BY ticker",
                (run_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM positions ORDER BY ticker").fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except sqlite3.Error as exc:
        log.error("get_open_positions failed: %s", exc)
        return []


def get_trade_history(
    ticker: str | None = None,
    limit: int = 100,
    *,
    run_id: int | None = None,
    db_path: Path | None = None,
) -> list[dict]:
    """Return recent trades, optionally filtered by ticker and/or backtest run."""
    try:
        conn = _connect(db_path)
        if run_id is not None:
            if ticker:
                rows = conn.execute(
                    "SELECT * FROM trades WHERE ticker = ? AND backtest_run_id = ? ORDER BY id DESC LIMIT ?",
                    (ticker, run_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM trades WHERE backtest_run_id = ? ORDER BY id DESC LIMIT ?",
                    (run_id, limit),
                ).fetchall()
        elif ticker:
            rows = conn.execute(
                "SELECT * FROM trades WHERE ticker = ? ORDER BY id DESC LIMIT ?",
                (ticker, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM trades ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except sqlite3.Error as exc:
        log.error("get_trade_history failed: %s", exc)
        return []


def get_agent_performance(
    agent: str,
    prompt_version: str | None = None,
    *,
    db_path: Path | None = None,
) -> dict:
    """Aggregate performance stats for an agent.

    Returns dict with: total_calls, avg_confidence, signal_distribution, avg_cost.
    """
    try:
        conn = _connect(db_path)

        if prompt_version:
            where = "WHERE agent = ? AND prompt_version = ?"
            params: tuple = (agent, prompt_version)
        else:
            where = "WHERE agent = ?"
            params = (agent,)

        total = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM agent_calls {where}", params
        ).fetchone()["cnt"]

        avg_cost_row = conn.execute(
            f"SELECT AVG(cost_usd) AS avg_cost FROM agent_calls {where}", params
        ).fetchone()
        avg_cost = avg_cost_row["avg_cost"] or 0.0

        sig_rows = conn.execute(
            f"SELECT signal, COUNT(*) AS cnt FROM agent_signals {where} GROUP BY signal",
            params,
        ).fetchall()
        signal_dist = {row["signal"]: row["cnt"] for row in sig_rows}

        avg_conf_row = conn.execute(
            f"SELECT AVG(confidence) AS avg_conf FROM agent_signals {where}", params
        ).fetchone()
        avg_confidence = avg_conf_row["avg_conf"] or 0.0

        conn.close()
        return {
            "total_calls": total,
            "avg_confidence": round(avg_confidence, 4),
            "signal_distribution": signal_dist,
            "avg_cost": round(avg_cost, 6),
        }
    except sqlite3.Error as exc:
        log.error("get_agent_performance failed for agent=%s: %s", agent, exc)
        return {"total_calls": 0, "avg_confidence": 0.0, "signal_distribution": {}, "avg_cost": 0.0}


def get_today_signals(
    trade_date: str,
    *,
    run_id: int | None = None,
    db_path: Path | None = None,
) -> list[dict]:
    """Return all agent_signals rows for the given trade_date.

    One row per ticker per agent.  Used by the dashboard /api/universe route.
    When *run_id* is provided (backtest mode) only signals from that run are returned.
    """
    try:
        conn = _connect(db_path)
        if run_id is not None:
            rows = conn.execute(
                "SELECT * FROM agent_signals WHERE trade_date = ? AND backtest_run_id = ? ORDER BY ticker, agent",
                (trade_date, run_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_signals WHERE trade_date = ? ORDER BY ticker, agent",
                (trade_date,),
            ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except sqlite3.Error as exc:
        log.error("get_today_signals failed for %s: %s", trade_date, exc)
        return []


def get_ticker_detail(
    ticker: str,
    trade_date: str,
    *,
    run_id: int | None = None,
    db_path: Path | None = None,
) -> dict:
    """Return analyst signals, researcher outputs, and trader decision for one ticker.

    All results are filtered to *trade_date*.  Used by /api/ticker/{ticker}.
    When *run_id* is provided (backtest mode) only data from that run is returned.

    Returns::

        {
            "signals":     [dict, ...],   # agent_signals rows (up to 3 analysts)
            "researchers": [dict, ...],   # researcher_outputs rows (bull + bear)
            "decision":    dict | None,   # latest trader_decision, or None
        }
    """
    empty: dict = {"signals": [], "researchers": [], "decision": None}
    try:
        conn = _connect(db_path)

        if run_id is not None:
            sig_rows = conn.execute(
                "SELECT * FROM agent_signals WHERE ticker = ? AND trade_date = ? AND backtest_run_id = ? ORDER BY agent",
                (ticker, trade_date, run_id),
            ).fetchall()
            res_rows = conn.execute(
                "SELECT * FROM researcher_outputs WHERE ticker = ? AND trade_date = ? AND backtest_run_id = ? ORDER BY side",
                (ticker, trade_date, run_id),
            ).fetchall()
            dec_row = conn.execute(
                "SELECT * FROM trader_decisions WHERE ticker = ? AND trade_date = ? AND backtest_run_id = ? ORDER BY id DESC LIMIT 1",
                (ticker, trade_date, run_id),
            ).fetchone()
        else:
            sig_rows = conn.execute(
                "SELECT * FROM agent_signals WHERE ticker = ? AND trade_date = ? ORDER BY agent",
                (ticker, trade_date),
            ).fetchall()
            res_rows = conn.execute(
                "SELECT * FROM researcher_outputs WHERE ticker = ? AND trade_date = ? ORDER BY side",
                (ticker, trade_date),
            ).fetchall()
            dec_row = conn.execute(
                "SELECT * FROM trader_decisions WHERE ticker = ? AND trade_date = ? ORDER BY id DESC LIMIT 1",
                (ticker, trade_date),
            ).fetchone()

        conn.close()
        return {
            "signals": [dict(r) for r in sig_rows],
            "researchers": [dict(r) for r in res_rows],
            "decision": dict(dec_row) if dec_row else None,
        }
    except sqlite3.Error as exc:
        log.error("get_ticker_detail failed for %s on %s: %s", ticker, trade_date, exc)
        return empty


def get_cost_summary(*, db_path: Path | None = None) -> dict:
    """Return API spend summary across agent_calls.

    Returns::

        {
            "today_usd":   float,  # sum of cost_usd where date(ts) = today
            "week_usd":    float,  # sum for current ISO calendar week
            "total_usd":   float,  # lifetime sum
            "calls_today": int,    # count of calls today
        }
    """
    zeros: dict = {"today_usd": 0.0, "week_usd": 0.0, "total_usd": 0.0, "calls_today": 0}
    try:
        conn = _connect(db_path)

        today_row = conn.execute(
            """SELECT COALESCE(SUM(cost_usd), 0.0) AS total,
                      COUNT(*) AS cnt
               FROM agent_calls
               WHERE date(ts) = date('now')""",
        ).fetchone()

        week_row = conn.execute(
            """SELECT COALESCE(SUM(cost_usd), 0.0) AS total
               FROM agent_calls
               WHERE strftime('%Y-%W', ts) = strftime('%Y-%W', 'now')""",
        ).fetchone()

        all_row = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0.0) AS total FROM agent_calls",
        ).fetchone()

        conn.close()
        return {
            "today_usd": round(today_row["total"], 6),
            "week_usd": round(week_row["total"], 6),
            "total_usd": round(all_row["total"], 6),
            "calls_today": today_row["cnt"],
        }
    except sqlite3.Error as exc:
        log.error("get_cost_summary failed: %s", exc)
        return zeros


def get_latest_health_check(*, db_path: Path | None = None) -> dict | None:
    """Return the most recent system_health row, or None if the table is empty."""
    try:
        conn = _connect(db_path)
        row = conn.execute(
            "SELECT * FROM system_health ORDER BY id DESC LIMIT 1",
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    except sqlite3.Error as exc:
        log.error("get_latest_health_check failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# Snapshot / health helpers
# ---------------------------------------------------------------------------

def insert_portfolio_snapshot(
    total_value: float,
    cash: float,
    invested: float,
    drawdown_pct: float,
    open_positions: int,
    *,
    starting_capital: float | None = None,
    realized_pnl: float | None = None,
    unrealized_pnl: float | None = None,
    commission_paid: float | None = None,
    backtest_run_id: int | None = None,
    db_path: Path | None = None,
) -> None:
    """Record an end-of-day portfolio snapshot."""
    try:
        conn = _connect(db_path)
        base_vals = (
            _utcnow(), total_value, cash, invested, drawdown_pct, open_positions,
            starting_capital, realized_pnl, unrealized_pnl, commission_paid,
        )
        if backtest_run_id is not None:
            conn.execute(
                """INSERT INTO portfolio_snapshots
                   (ts, total_value_usd, cash_usd, invested_usd,
                    drawdown_pct, open_positions,
                    starting_capital, realized_pnl, unrealized_pnl, commission_paid, backtest_run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals + (backtest_run_id,),
            )
        else:
            conn.execute(
                """INSERT INTO portfolio_snapshots
                   (ts, total_value_usd, cash_usd, invested_usd,
                    drawdown_pct, open_positions,
                    starting_capital, realized_pnl, unrealized_pnl, commission_paid)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                base_vals,
            )
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        log.error("insert_portfolio_snapshot failed: %s", exc)


def get_latest_snapshot(
    *,
    run_id: int | None = None,
    db_path: Path | None = None,
) -> dict | None:
    """Return the most recent portfolio snapshot, or None if no snapshots exist.

    When *run_id* is provided (backtest mode) only snapshots from that run are considered.
    """
    try:
        conn = _connect(db_path)
        if run_id is not None:
            row = conn.execute(
                "SELECT * FROM portfolio_snapshots WHERE backtest_run_id = ? ORDER BY id DESC LIMIT 1",
                (run_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM portfolio_snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        conn.close()
        return dict(row) if row else None
    except sqlite3.Error as exc:
        log.error("get_latest_snapshot failed: %s", exc)
        return None


def insert_blocked_signal(
    trade_date: str,
    ticker: str,
    direction: str,
    conviction: float,
    block_reason: str,
    *,
    trader_summary: str | None = None,
    bull_conviction: float | None = None,
    bear_conviction: float | None = None,
    db_path: Path | None = None,
) -> int:
    """Insert a row into blocked_signals and return the new row id.

    Called by the risk manager when a valid signal (e.g. SELL) is blocked by
    a hard rule (e.g. long_only) so the signal is preserved for later analysis.
    """
    try:
        conn = _connect(db_path)
        cur = conn.execute(
            """INSERT INTO blocked_signals
               (trade_date, ticker, direction, conviction, block_reason,
                trader_summary, bull_conviction, bear_conviction)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (trade_date, ticker, direction, conviction, block_reason,
             trader_summary, bull_conviction, bear_conviction),
        )
        conn.commit()
        conn.close()
        return cur.lastrowid
    except sqlite3.Error as exc:
        log.error("insert_blocked_signal failed for %s %s: %s", direction, ticker, exc)
        return -1


def insert_health_check(
    claude_ok: int,
    alpaca_ok: int,
    yfinance_ok: int,
    data_fresh: int,
    kill_switch_on: int,
    notes: str,
    *,
    db_path: Path | None = None,
) -> None:
    """Record a system health check."""
    try:
        conn = _connect(db_path)
        conn.execute(
            """INSERT INTO system_health
               (ts, claude_api_ok, alpaca_api_ok, yfinance_ok,
                data_fresh, kill_switch_on, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (_utcnow(), claude_ok, alpaca_ok, yfinance_ok, data_fresh, kill_switch_on, notes),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        log.error("insert_health_check failed: %s", exc)


# ---------------------------------------------------------------------------
# LLM response cache
# ---------------------------------------------------------------------------


def get_cached_response(
    cache_key: str,
    *,
    db_path: Path | None = None,
) -> dict | None:
    """Return a cached LLM response by its cache key, or None on miss."""
    try:
        conn = _connect(db_path)
        row = conn.execute(
            "SELECT * FROM llm_response_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    except sqlite3.Error as exc:
        log.error("get_cached_response failed for key=%s: %s", cache_key[:16], exc)
        return None


@_with_retry(max_retries=5, base_delay=0.5)
def insert_cached_response(
    cache_key: str,
    agent: str,
    prompt_version: str,
    ticker: str,
    trade_date: str,
    model: str,
    raw_response: str,
    input_tokens: int,
    output_tokens: int,
    *,
    db_path: Path | None = None,
) -> None:
    """Store an LLM response in the cache. Silently ignores duplicate keys."""
    try:
        conn = _connect(db_path)
        conn.execute(
            """INSERT OR IGNORE INTO llm_response_cache
               (cache_key, agent, prompt_version, ticker, trade_date,
                model, raw_response, input_tokens, output_tokens, created_ts)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                cache_key, agent, prompt_version, ticker, trade_date,
                model, raw_response, input_tokens, output_tokens, _utcnow(),
            ),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        if "database is locked" in str(exc).lower():
            raise
        log.error("insert_cached_response failed for key=%s: %s", cache_key[:16], exc)


# ---------------------------------------------------------------------------
# Pending trades
# ---------------------------------------------------------------------------


def insert_pending_trade(
    ticker: str,
    direction: str,
    suggested_shares: int | None,
    suggested_price: float | None,
    conviction: int | None,
    confidence: float | None,
    primary_reason: str | None,
    hold_days: int | None,
    trader_decision_id: int | None,
    expires_at: str,
    *,
    stop_price: float | None = None,
    db_path: Path | None = None,
) -> int:
    """Insert a pending trade with status='pending'. Returns the row id.

    Args:
        stop_price: ATR-based stop price from risk_manager.evaluate_trade().
            Stored so execute_approved_trade() can use the same stop that was
            computed at decision time. NULL for legacy rows — executor falls back
            to fixed stop_loss_pct.
    """
    try:
        conn = _connect(db_path)
        cur = conn.execute(
            """INSERT INTO pending_trades
               (ts, ticker, direction, suggested_shares, suggested_price,
                conviction, confidence, primary_reason, hold_days,
                status, expires_at, trader_decision_id, stop_price)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
            (
                _utcnow(), ticker, direction, suggested_shares, suggested_price,
                conviction, confidence, primary_reason, hold_days,
                expires_at, trader_decision_id, stop_price,
            ),
        )
        conn.commit()
        row_id = cur.lastrowid
        conn.close()
        return row_id  # type: ignore[return-value]
    except sqlite3.Error as exc:
        log.error("insert_pending_trade failed: %s", exc)
        return -1


def get_pending_trades(*, db_path: Path | None = None) -> list[dict]:
    """Return pending trades that have not yet expired.

    Only rows where status='pending' AND expires_at > current UTC time
    are returned.  Expired rows are silently excluded.
    """
    try:
        conn = _connect(db_path)
        now = _utcnow()
        rows = conn.execute(
            """SELECT * FROM pending_trades
               WHERE status = 'pending' AND expires_at > ?
               ORDER BY id""",
            (now,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except sqlite3.Error as exc:
        log.error("get_pending_trades failed: %s", exc)
        return []


def approve_pending_trade(
    trade_id: int,
    *,
    db_path: Path | None = None,
) -> bool:
    """Mark a pending trade as approved.

    Returns True on success, False if the row is not found or has
    already been approved/rejected/expired.
    """
    try:
        conn = _connect(db_path)
        cur = conn.execute(
            """UPDATE pending_trades
               SET status = 'approved', approved_ts = ?
               WHERE id = ? AND status = 'pending'""",
            (_utcnow(), trade_id),
        )
        conn.commit()
        changed = cur.rowcount > 0
        conn.close()
        return changed
    except sqlite3.Error as exc:
        log.error("approve_pending_trade failed for id=%d: %s", trade_id, exc)
        return False


def reject_pending_trade(
    trade_id: int,
    reason: str,
    *,
    db_path: Path | None = None,
) -> bool:
    """Mark a pending trade as rejected with a reason.

    Returns True on success, False if the row is not found or has
    already been actioned.
    """
    try:
        conn = _connect(db_path)
        cur = conn.execute(
            """UPDATE pending_trades
               SET status = 'rejected', rejected_ts = ?, rejection_reason = ?
               WHERE id = ? AND status = 'pending'""",
            (_utcnow(), reason, trade_id),
        )
        conn.commit()
        changed = cur.rowcount > 0
        conn.close()
        return changed
    except sqlite3.Error as exc:
        log.error("reject_pending_trade failed for id=%d: %s", trade_id, exc)
        return False


def expire_stale_pending_trades(*, db_path: Path | None = None) -> int:
    """Expire all pending trades whose expires_at has passed.

    Returns the number of rows expired.  Called at the start of each
    morning run.
    """
    try:
        conn = _connect(db_path)
        now = _utcnow()
        cur = conn.execute(
            """UPDATE pending_trades
               SET status = 'expired'
               WHERE status = 'pending' AND expires_at <= ?""",
            (now,),
        )
        conn.commit()
        count = cur.rowcount
        conn.close()
        return count
    except sqlite3.Error as exc:
        log.error("expire_stale_pending_trades failed: %s", exc)
        return 0


def get_pending_trade_by_id(
    trade_id: int,
    *,
    db_path: Path | None = None,
) -> dict | None:
    """Return a single pending trade row by id, or None if not found."""
    try:
        conn = _connect(db_path)
        row = conn.execute(
            "SELECT * FROM pending_trades WHERE id = ?", (trade_id,)
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    except sqlite3.Error as exc:
        log.error("get_pending_trade_by_id failed for id=%d: %s", trade_id, exc)
        return None


# ---------------------------------------------------------------------------
# Backtest runs
# ---------------------------------------------------------------------------


def insert_backtest_run(
    split: str,
    starting_capital: float,
    tickers: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    long_only: bool | None = None,
    *,
    db_path: Path | None = None,
) -> int:
    """Record a new backtest run. Returns the row id (-1 on failure)."""
    try:
        conn = _connect(db_path)
        cur = conn.execute(
            """INSERT INTO backtest_runs
               (started_ts, status, split, starting_capital, tickers,
                start_date, end_date, long_only)
               VALUES (?, 'running', ?, ?, ?, ?, ?, ?)""",
            (
                _utcnow(), split, starting_capital,
                json.dumps(tickers) if tickers else None,
                start_date, end_date,
                1 if long_only else (0 if long_only is False else None),
            ),
        )
        conn.commit()
        row_id = cur.lastrowid
        conn.close()
        return row_id
    except sqlite3.Error as exc:
        log.error("insert_backtest_run failed: %s", exc)
        return -1


def finish_backtest_run(
    run_id: int,
    status: str = "completed",
    error: str | None = None,
    *,
    db_path: Path | None = None,
) -> None:
    """Mark a backtest run as completed or failed."""
    try:
        conn = _connect(db_path)
        conn.execute(
            """UPDATE backtest_runs
               SET finished_ts = ?, status = ?, error = ?
               WHERE id = ?""",
            (_utcnow(), status, error, run_id),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        log.error("finish_backtest_run failed for id=%d: %s", run_id, exc)


def get_interrupted_backtest_run(
    *,
    db_path: Path | None = None,
) -> dict | None:
    """Return the most recent backtest run with status='running', or None."""
    try:
        conn = _connect(db_path)
        row = conn.execute(
            """SELECT * FROM backtest_runs
               WHERE status = 'running'
               ORDER BY id DESC LIMIT 1""",
        ).fetchone()
        conn.close()
        if row is None:
            return None
        result = dict(row)
        if result.get("tickers"):
            result["tickers"] = json.loads(result["tickers"])
        return result
    except sqlite3.Error as exc:
        log.error("get_interrupted_backtest_run failed: %s", exc)
        return None


def cancel_stale_backtest_runs(*, db_path: Path | None = None) -> int:
    """Mark all 'running' backtest_runs as 'interrupted'. Returns count."""
    try:
        conn = _connect(db_path)
        cur = conn.execute(
            """UPDATE backtest_runs
               SET status = 'interrupted', finished_ts = ?
               WHERE status = 'running'""",
            (_utcnow(),),
        )
        conn.commit()
        count = cur.rowcount
        conn.close()
        return count
    except sqlite3.Error as exc:
        log.error("cancel_stale_backtest_runs failed: %s", exc)
        return 0


def get_backtest_runs(*, db_path: Path | None = None) -> list[dict]:
    """Return all backtest runs ordered newest-first.

    Used by the dashboard ``/api/backtest/runs`` endpoint to populate the
    run-selector dropdown in backtest mode.
    """
    try:
        conn = _connect(db_path)
        rows = conn.execute(
            "SELECT * FROM backtest_runs ORDER BY started_ts DESC"
        ).fetchall()
        conn.close()
        result = []
        for row in rows:
            r = dict(row)
            if r.get("tickers"):
                try:
                    r["tickers"] = json.loads(r["tickers"])
                except (json.JSONDecodeError, TypeError):
                    pass
            result.append(r)
        return result
    except sqlite3.Error as exc:
        log.error("get_backtest_runs failed: %s", exc)
        return []


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="[%(levelname)s] %(message)s",
    )

    test_db = _DEFAULT_DB_PATH
    init_db(test_db)

    row_id = insert_agent_call(
        agent="test_agent",
        model="claude-haiku-4-5-20251001",
        prompt_version="test_v1",
        ticker="AAPL",
        trade_date="2025-03-14",
        input_tokens=100,
        output_tokens=50,
        latency_ms=500,
        cost_usd=estimate_cost("claude-haiku-4-5-20251001", 100, 50),
        raw_prompt="test prompt",
        raw_response='{"signal": 1}',
        parsed_output=json.dumps({"signal": 1}),
        db_path=test_db,
    )
    log.info("Test agent_call inserted: id=%d", row_id)

    conn = _connect(test_db)
    row = conn.execute("SELECT * FROM agent_calls WHERE id = ?", (row_id,)).fetchone()
    conn.close()

    if row:
        log.info("Query returned: %s", dict(row))
        log.info("db.py self-test passed")
    else:
        log.error("Self-test FAILED — inserted row not found")
