"""
Build compact backtest / production snapshot digests for humans and LLMs.

Reads ./backtesting/trading.db and ./backtesting/logs/*.json (JSONL, one object
per line). Does NOT load raw_prompt / raw_response into aggregations — only
counts, sums, and distributions — so logs can be very large without huge memory.

Outputs:
  backtesting/digest.json  — machine-readable (~few KB)
  backtesting/DIGEST.md    — short narrative you can paste into chat

Usage:
  python scripts/summarize_backtest_snapshot.py
  python scripts/summarize_backtest_snapshot.py --snapshots-dir path/to/snap
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {r[0] for r in rows}


def _safe_query(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[tuple]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _summarize_db(db_path: Path) -> dict[str, Any]:
    if not db_path.is_file():
        return {"error": f"Missing database: {db_path}"}

    conn = sqlite3.connect(db_path)
    tables = _table_names(conn)
    out: dict[str, Any] = {"path": str(db_path), "tables": sorted(tables)}

    if "backtest_runs" in tables:
        rows = _safe_query(
            conn,
            """SELECT id, status, split, started_ts, finished_ts, starting_capital,
                      substr(error, 1, 200) AS err_preview
               FROM backtest_runs ORDER BY id DESC LIMIT 20""",
        )
        out["backtest_runs"] = [
            {
                "id": r[0],
                "status": r[1],
                "split": r[2],
                "started_ts": r[3],
                "finished_ts": r[4],
                "starting_capital": r[5],
                "error_preview": r[6],
            }
            for r in rows
        ]

    if "agent_calls" in tables:
        totals = _safe_query(
            conn,
            """SELECT COUNT(*),
                      COALESCE(SUM(input_tokens), 0),
                      COALESCE(SUM(output_tokens), 0),
                      COALESCE(SUM(cost_usd), 0),
                      MIN(trade_date), MAX(trade_date),
                      MIN(ts), MAX(ts)
               FROM agent_calls""",
        )
        if totals:
            t = totals[0]
            out["agent_calls_totals"] = {
                "rows": t[0],
                "input_tokens": int(t[1]),
                "output_tokens": int(t[2]),
                "cost_usd": round(float(t[3]), 6),
                "trade_date_min": t[4],
                "trade_date_max": t[5],
                "ts_min": t[6],
                "ts_max": t[7],
            }
        by_agent = _safe_query(
            conn,
            """SELECT agent, COUNT(*),
                      COALESCE(SUM(input_tokens), 0),
                      COALESCE(SUM(output_tokens), 0),
                      COALESCE(SUM(cost_usd), 0)
               FROM agent_calls GROUP BY agent ORDER BY COUNT(*) DESC""",
        )
        out["agent_calls_by_agent"] = [
            {
                "agent": r[0],
                "calls": r[1],
                "input_tokens": int(r[2]),
                "output_tokens": int(r[3]),
                "cost_usd": round(float(r[4]), 6),
            }
            for r in by_agent
        ]

    if "agent_signals" in tables:
        dist = _safe_query(
            conn,
            "SELECT agent, signal, COUNT(*) FROM agent_signals GROUP BY agent, signal",
        )
        out["agent_signals_distribution"] = [
            {"agent": r[0], "signal": r[1], "count": r[2]} for r in dist
        ]

    if "researcher_outputs" in tables:
        side = _safe_query(
            conn,
            "SELECT side, COUNT(*) FROM researcher_outputs GROUP BY side",
        )
        out["researcher_outputs_by_side"] = [{"side": r[0], "count": r[1]} for r in side]

    if "trader_decisions" in tables:
        d = _safe_query(
            conn,
            "SELECT decision, COUNT(*) FROM trader_decisions GROUP BY decision ORDER BY COUNT(*) DESC",
        )
        out["trader_decisions"] = [{"decision": r[0], "count": r[1]} for r in d]

    if "trades" in tables:
        by_status = _safe_query(
            conn,
            "SELECT status, COUNT(*) FROM trades GROUP BY status",
        )
        out["trades_by_status"] = [{"status": r[0], "count": r[1]} for r in by_status]
        closed = _safe_query(
            conn,
            """SELECT COUNT(*), COALESCE(SUM(pnl_usd), 0),
                      SUM(CASE WHEN pnl_usd > 0 THEN 1 ELSE 0 END)
               FROM trades WHERE status = 'closed' AND pnl_usd IS NOT NULL""",
        )
        if closed and closed[0][0]:
            n, pnl_sum, wins = closed[0]
            out["trades_closed"] = {
                "count": n,
                "pnl_usd_sum": round(float(pnl_sum), 4),
                "wins": int(wins),
                "win_rate": round(wins / n, 4) if n else None,
            }

    if "portfolio_snapshots" in tables:
        snap = _safe_query(
            conn,
            """SELECT COUNT(*),
                      MIN(ts), MAX(ts),
                      MIN(total_value_usd), MAX(total_value_usd),
                      MIN(drawdown_pct), MAX(starting_capital)
               FROM portfolio_snapshots""",
        )
        if snap:
            r = snap[0]
            out["portfolio_snapshots"] = {
                "rows": r[0],
                "ts_min": r[1],
                "ts_max": r[2],
                "equity_min": r[3],
                "equity_max": r[4],
                "worst_drawdown_pct": r[5],
                "starting_capital_sample": r[6],
            }

    if "llm_response_cache" in tables:
        n = _safe_query(conn, "SELECT COUNT(*) FROM llm_response_cache")
        if n:
            out["llm_response_cache_rows"] = n[0][0]

    conn.close()
    return out


@dataclass
class _LogAgg:
    lines_ok: int = 0
    lines_bad: int = 0
    agents: Counter = field(default_factory=Counter)
    models: Counter = field(default_factory=Counter)
    trade_dates: Counter = field(default_factory=Counter)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms_sum: int = 0
    ts_first: str | None = None
    ts_last: str | None = None


def _summarize_log_file(path: Path) -> dict[str, Any]:
    agg = _LogAgg()
    size = path.stat().st_size
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                agg.lines_bad += 1
                continue
            agg.lines_ok += 1
            agent = o.get("agent")
            if agent:
                agg.agents[str(agent)] += 1
            model = o.get("model")
            if model:
                agg.models[str(model)] += 1
            td = o.get("trade_date")
            if td:
                agg.trade_dates[str(td)] += 1
            agg.input_tokens += int(o.get("input_tokens") or 0)
            agg.output_tokens += int(o.get("output_tokens") or 0)
            agg.cost_usd += float(o.get("cost_usd") or 0.0)
            agg.latency_ms_sum += int(o.get("latency_ms") or 0)
            ts = o.get("ts")
            if isinstance(ts, str):
                if agg.ts_first is None:
                    agg.ts_first = ts
                agg.ts_last = ts

    dates_sorted = sorted(agg.trade_dates.keys())
    return {
        "file": path.name,
        "bytes": size,
        "lines_parsed": agg.lines_ok,
        "lines_invalid_json": agg.lines_bad,
        "wall_ts_first": agg.ts_first,
        "wall_ts_last": agg.ts_last,
        "simulated_trade_dates_distinct": len(agg.trade_dates),
        "simulated_trade_date_min": dates_sorted[0] if dates_sorted else None,
        "simulated_trade_date_max": dates_sorted[-1] if dates_sorted else None,
        "top_simulated_trade_dates": agg.trade_dates.most_common(8),
        "agents": dict(agg.agents.most_common(20)),
        "models": dict(agg.models.most_common(10)),
        "input_tokens": agg.input_tokens,
        "output_tokens": agg.output_tokens,
        "cost_usd": round(agg.cost_usd, 6),
        "avg_latency_ms": round(agg.latency_ms_sum / agg.lines_ok, 1)
        if agg.lines_ok
        else None,
    }


def _summarize_logs(logs_dir: Path) -> dict[str, Any]:
    if not logs_dir.is_dir():
        return {"error": f"No logs directory: {logs_dir}"}
    files = sorted(logs_dir.glob("*.json"))
    if not files:
        return {"error": f"No *.json in {logs_dir}"}
    per_file = [_summarize_log_file(p) for p in files]
    merged = {
        "lines_parsed": sum(p["lines_parsed"] for p in per_file),
        "lines_invalid_json": sum(p["lines_invalid_json"] for p in per_file),
        "input_tokens": sum(p["input_tokens"] for p in per_file),
        "output_tokens": sum(p["output_tokens"] for p in per_file),
        "cost_usd": round(sum(p["cost_usd"] for p in per_file), 6),
        "files": per_file,
    }
    return merged


def _render_md(digest: dict[str, Any]) -> str:
    lines: list[str] = [
        "# Backtest / snapshot digest",
        "",
        f"_Generated {datetime.now().isoformat(timespec='seconds')}_",
        "",
    ]
    if "database" in digest:
        db = digest["database"]
        lines.append("## Database")
        if "error" in db:
            lines.append(f"- {db['error']}")
        else:
            if "agent_calls_totals" in db:
                t = db["agent_calls_totals"]
                lines.append(
                    f"- **agent_calls:** {t['rows']} rows; tokens in/out "
                    f"{t['input_tokens']:,} / {t['output_tokens']:,}; "
                    f"cost **${t['cost_usd']:.4f}**"
                )
                lines.append(
                    f"- **simulated trade_date range (DB):** {t['trade_date_min']} -> {t['trade_date_max']}"
                )
            if "agent_calls_by_agent" in db:
                lines.append("- **Calls by agent:**")
                for row in db["agent_calls_by_agent"][:12]:
                    lines.append(
                        f"  - {row['agent']}: {row['calls']} calls, "
                        f"${row['cost_usd']:.4f}"
                    )
            if "trader_decisions" in db:
                lines.append("- **Trader decisions:**")
                for row in db["trader_decisions"]:
                    lines.append(f"  - {row['decision']}: {row['count']}")
            if "trades_closed" in db:
                tc = db["trades_closed"]
                lines.append(
                    f"- **Closed trades:** {tc['count']}; "
                    f"P&L sum ${tc['pnl_usd_sum']:.2f}; "
                    f"win rate {tc['win_rate']}"
                )
            if "portfolio_snapshots" in db:
                ps = db["portfolio_snapshots"]
                emin, emax = ps["equity_min"], ps["equity_max"]
                eq_s = "n/a"
                if emin is not None and emax is not None:
                    eq_s = f"${float(emin):.2f} / ${float(emax):.2f}"
                elif emin is not None:
                    eq_s = f"${float(emin):.2f} / n/a"
                elif emax is not None:
                    eq_s = f"n/a / ${float(emax):.2f}"
                lines.append(
                    f"- **Portfolio snapshots:** {ps['rows']} rows; "
                    f"equity min/max {eq_s}; "
                    f"worst drawdown {ps['worst_drawdown_pct']}"
                )
            if "backtest_runs" in db:
                lines.append("- **Recent backtest_runs:**")
                for r in db["backtest_runs"][:5]:
                    lines.append(
                        f"  - id={r['id']} {r['status']} split={r['split']} "
                        f"started={r['started_ts']}"
                    )
        lines.append("")

    if "json_logs" in digest:
        jl = digest["json_logs"]
        lines.append("## JSON logs (LLM black box)")
        if "error" in jl:
            lines.append(f"- {jl['error']}")
        else:
            lines.append(
                f"- **Lines:** {jl['lines_parsed']:,} parsed; "
                f"{jl['lines_invalid_json']} bad JSON"
            )
            lines.append(
                f"- **Tokens (from log):** in/out "
                f"{jl['input_tokens']:,} / {jl['output_tokens']:,}; "
                f"cost **${jl['cost_usd']:.4f}**"
            )
            for f in jl.get("files", []):
                lines.append(
                    f"- **{f['file']}:** trade dates {f.get('simulated_trade_date_min')} -> "
                    f"{f.get('simulated_trade_date_max')} "
                    f"({f.get('simulated_trade_dates_distinct')} distinct); "
                    f"wall {f.get('wall_ts_first')} -> {f.get('wall_ts_last')}"
                )
        lines.append("")

    lines.append(
        "_Full structured data: `digest.json`. "
        "Paste this file or `DIGEST.md` into chat for analysis. "
        "Do not paste raw DB or full JSON logs._"
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize backtesting snapshot in ./backtesting")
    parser.add_argument(
        "--snapshots-dir",
        type=Path,
        default=Path("backtesting"),
        help="Directory with trading.db and logs/ (default: ./backtesting)",
    )
    args = parser.parse_args()
    base: Path = args.snapshots_dir
    db_path = base / "trading.db"
    logs_dir = base / "logs"

    digest = {
        "database": _summarize_db(db_path),
        "json_logs": _summarize_logs(logs_dir),
    }
    base.mkdir(parents=True, exist_ok=True)
    json_path = base / "digest.json"
    md_path = base / "DIGEST.md"
    json_path.write_text(json.dumps(digest, indent=2), encoding="utf-8")
    md_path.write_text(_render_md(digest), encoding="utf-8")
    print(f"Wrote {json_path} ({json_path.stat().st_size:,} bytes)")
    print(f"Wrote {md_path} ({md_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
