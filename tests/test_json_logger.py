"""
test_json_logger.py — Tests for utils/json_logger.py.

Tier 1: LOG_DIR env var override + basic append behavior.
Focus on fresh-deploy scenarios (missing dirs, env var routing).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from utils.json_logger import _log_dir, append_to_daily_log


# ---------------------------------------------------------------------------
# _log_dir() — env var vs config fallback
# ---------------------------------------------------------------------------


class TestLogDir:
    def test_uses_env_var_when_set(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        custom_dir = tmp_path / "custom_logs"
        monkeypatch.setenv("LOG_DIR", str(custom_dir))
        result = _log_dir()
        assert result == custom_dir

    def test_falls_back_to_config_when_env_not_set(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("LOG_DIR", raising=False)
        result = _log_dir()
        # Should return the config value ("logs") or fallback "logs"
        assert result == Path("logs")


# ---------------------------------------------------------------------------
# append_to_daily_log — creates dirs and writes JSON lines
# ---------------------------------------------------------------------------


class TestAppendToDailyLog:
    def test_creates_log_dir_and_writes_entry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        log_dir = tmp_path / "fresh_logs"
        monkeypatch.setenv("LOG_DIR", str(log_dir))

        entry = {"agent": "technical", "ticker": "AAPL", "tokens": 100}
        append_to_daily_log(entry)

        # Directory should have been created
        assert log_dir.exists()
        # Should have exactly one .json file
        files = list(log_dir.glob("*.json"))
        assert len(files) == 1

        # Content should be valid JSON lines
        content = files[0].read_text(encoding="utf-8").strip()
        parsed = json.loads(content)
        assert parsed["agent"] == "technical"
        assert parsed["ticker"] == "AAPL"

    def test_appends_multiple_entries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        log_dir = tmp_path / "multi_logs"
        monkeypatch.setenv("LOG_DIR", str(log_dir))

        append_to_daily_log({"idx": 1})
        append_to_daily_log({"idx": 2})
        append_to_daily_log({"idx": 3})

        files = list(log_dir.glob("*.json"))
        assert len(files) == 1
        lines = files[0].read_text(encoding="utf-8").strip().split("\n")
        assert len(lines) == 3
        assert json.loads(lines[0])["idx"] == 1
        assert json.loads(lines[2])["idx"] == 3
