"""
json_logger.py — JSON black box logger for forensic LLM call records.

Appends one entry per LLM call to a daily JSON file (logs/YYYY-MM-DD.json).
These files are append-only and never deleted.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from config.loader import load_config

log = logging.getLogger(__name__)


def _log_dir() -> Path:
    """Resolve the log directory from LOG_DIR env var, config, or 'logs' fallback."""
    env = os.environ.get("LOG_DIR")
    if env:
        return Path(env)
    try:
        cfg = load_config()
        return Path(cfg["logging"]["log_dir"])
    except Exception:
        return Path("logs")


def append_to_daily_log(entry: dict) -> None:
    """Append an LLM call record to today's JSON log file.

    The file is ``logs/YYYY-MM-DD.json`` — one JSON object per line
    (JSON Lines format).  Opened in append mode ("a") so partial writes
    never destroy earlier records.
    """
    log_dir = _log_dir()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path = log_dir / f"{today}.json"

    try:
        log_dir.mkdir(parents=True, exist_ok=True)

        line = json.dumps(entry, default=str)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as exc:
        log.error("Failed to write JSON log to %s: %s", path, exc)
