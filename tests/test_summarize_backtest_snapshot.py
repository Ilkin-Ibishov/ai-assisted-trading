"""Tests for scripts/summarize_backtest_snapshot.py (aggregate-only digest)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SUMMARIZE = REPO_ROOT / "scripts" / "summarize_backtest_snapshot.py"


@pytest.fixture
def tiny_snapshot(tmp_path: Path) -> Path:
    """Minimal DB + one JSONL file."""
    snap = tmp_path / "snap"
    logs = snap / "logs"
    logs.mkdir(parents=True)

    db = snap / "trading.db"
    conn = sqlite3.connect(db)
    conn.execute(
        """CREATE TABLE agent_calls (
            id INTEGER PRIMARY KEY,
            ts TEXT, agent TEXT, model TEXT, ticker TEXT, trade_date TEXT,
            input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL
        )"""
    )
    conn.execute(
        "INSERT INTO agent_calls VALUES (1,'t','news_analyst','m','X','2022-01-03',10,20,0.01)"
    )
    conn.execute(
        "INSERT INTO agent_calls VALUES (2,'t','trader','m','X','2022-01-04',100,50,0.05)"
    )
    conn.commit()
    conn.close()

    log_line = {
        "ts": "2026-01-01T00:00:00+00:00",
        "agent": "news_analyst",
        "model": "gemini-test",
        "trade_date": "2022-01-03",
        "input_tokens": 5,
        "output_tokens": 5,
        "cost_usd": 0.001,
        "latency_ms": 100,
    }
    (logs / "2026-01-01.json").write_text(json.dumps(log_line) + "\n", encoding="utf-8")
    return snap


def test_digest_writes_small_files(tiny_snapshot: Path) -> None:
    root = tiny_snapshot.parent
    dest = root / "backtesting"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(tiny_snapshot, dest)

    proc = subprocess.run(
        [sys.executable, str(SUMMARIZE), "--snapshots-dir", str(dest)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    dj = dest / "digest.json"
    dm = dest / "DIGEST.md"
    assert dj.is_file() and dm.is_file()
    assert dj.stat().st_size < 50_000
    data = json.loads(dj.read_text(encoding="utf-8"))
    assert data["database"]["agent_calls_totals"]["rows"] == 2
    assert data["json_logs"]["lines_parsed"] == 1
    assert data["json_logs"]["cost_usd"] > 0
