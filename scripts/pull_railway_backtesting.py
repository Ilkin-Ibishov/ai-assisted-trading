"""
Stream production SQLite DB and JSON logs from Railway into ./backtesting/.

Requires: Railway CLI logged in and project linked (`railway link`).
Paths match start.sh on the server: DB_PATH=/data/db/trading.db, LOG_DIR=/data/logs.
"""

from __future__ import annotations

import base64
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKTESTING_DIR = PROJECT_ROOT / "backtesting"


def _railway_cmd() -> list[str]:
    """Resolve Railway CLI for subprocess (Windows needs railway.cmd)."""
    exe = shutil.which("railway.cmd") or shutil.which("railway")
    if not exe:
        raise FileNotFoundError(
            "Railway CLI not found in PATH. Install: npm i -g @railway/cli"
        )
    return [exe]


def _ssh_run(argv: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        _railway_cmd() + ["ssh", "--", *argv],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def ssh_cat_bytes(remote_path: str, local_path: Path, *, cwd: Path) -> None:
    """Copy a remote file via base64 over `railway ssh` (plain `cat` can corrupt binary)."""
    local_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        _railway_cmd() + ["ssh", "--", "base64", "-w0", remote_path],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="ascii",
        errors="strict",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"railway ssh base64 {remote_path} failed (exit {proc.returncode}): "
            f"{proc.stderr[:2000]!r}"
        )
    b64 = proc.stdout.replace("\n", "").replace("\r", "").strip()
    raw = base64.b64decode(b64, validate=True)
    local_path.write_bytes(raw)


def list_remote_logs(*, cwd: Path) -> list[str]:
    proc = _ssh_run(["ls", "-1", "/data/logs"], cwd=cwd)
    if proc.returncode != 0:
        raise RuntimeError(f"ls /data/logs failed: {proc.stderr}")
    names = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return [n for n in names if n.endswith(".json")]


def export_backtest_runs(db_path: Path, dest: Path) -> None:
    """Small JSON sidecar for quick inspection (full DB remains authoritative)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM backtest_runs ORDER BY id ASC"
        ).fetchall()
        conn.close()
    except sqlite3.DatabaseError as exc:
        try:
            conn = sqlite3.connect(db_path)
            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                ).fetchall()
            ]
            conn.close()
        except sqlite3.DatabaseError:
            tables = []
        dest.write_text(
            json.dumps(
                {
                    "error": str(exc),
                    "hint": (
                        "If the table is missing, production may be on an older schema; "
                        "backtest state is still in agent_calls / JSON logs."
                    ),
                    "tables": tables,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return
    payload = [dict(r) for r in rows]
    dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def main() -> int:
    BACKTESTING_DIR.mkdir(parents=True, exist_ok=True)
    print("Pulling /data/db/trading.db ...")
    ssh_cat_bytes("/data/db/trading.db", BACKTESTING_DIR / "trading.db", cwd=PROJECT_ROOT)
    sz = (BACKTESTING_DIR / "trading.db").stat().st_size
    print(f"  -> backtesting/trading.db ({sz:,} bytes)")

    print("Listing /data/logs ...")
    logs = list_remote_logs(cwd=PROJECT_ROOT)
    if not logs:
        print("  (no .json files in /data/logs)")
    for name in logs:
        remote = f"/data/logs/{name}"
        local = BACKTESTING_DIR / "logs" / name
        print(f"Pulling {remote} ...")
        ssh_cat_bytes(remote, local, cwd=PROJECT_ROOT)
        print(f"  -> {local.relative_to(PROJECT_ROOT)} ({local.stat().st_size:,} bytes)")

    db_file = BACKTESTING_DIR / "trading.db"
    export_backtest_runs(db_file, BACKTESTING_DIR / "backtest_runs.json")
    print(f"Wrote {BACKTESTING_DIR / 'backtest_runs.json'} (summary of backtest_runs table)")

    readme = BACKTESTING_DIR / "README.md"
    readme.write_text(
        "# Railway backtesting snapshot\n\n"
        "- `trading.db` — full SQLite from `/data/db/trading.db` "
        "(schema matches whatever is deployed; may omit `backtest_runs` on older builds)\n"
        "- `logs/*.json` — daily JSONL logs from `/data/logs`\n"
        "- `backtest_runs.json` — rows from `backtest_runs`, or error + `tables` list\n\n"
        "Transfer uses `base64 -w0` over `railway ssh` (raw `cat` can corrupt binary on Windows).\n\n"
        "Regenerate: `python scripts/pull_railway_backtesting.py` (repo root, Railway CLI linked).\n"
        "Summary for LLMs: `python scripts/summarize_backtest_snapshot.py` -> `DIGEST.md` + `digest.json`.\n",
        encoding="utf-8",
    )
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
