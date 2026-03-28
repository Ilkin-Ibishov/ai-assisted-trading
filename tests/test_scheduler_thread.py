"""
test_scheduler_thread.py — Tests for scheduler/scheduler.py thread wrapper.

Only tests start_scheduler_thread() — not the individual jobs (those call
external APIs and are Tier 2). Focus: thread lifecycle and crash handling.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


class TestStartSchedulerThread:
    """Tests for start_scheduler_thread()."""

    def test_thread_starts_and_is_alive(self) -> None:
        """Thread should start and report is_alive() = True."""
        # Mock start_scheduler to block briefly then return (not infinite loop)
        with patch("scheduler.scheduler.start_scheduler", side_effect=lambda: time.sleep(2)):
            from scheduler.scheduler import start_scheduler_thread
            t = start_scheduler_thread()
            assert t.is_alive()
            # Let it finish
            t.join(timeout=5)

    def test_thread_is_daemon(self) -> None:
        """Thread must be a daemon so it dies when the main process exits."""
        with patch("scheduler.scheduler.start_scheduler", side_effect=lambda: time.sleep(0.1)):
            from scheduler.scheduler import start_scheduler_thread
            t = start_scheduler_thread()
            assert t.daemon is True
            t.join(timeout=3)

    def test_thread_name(self) -> None:
        """Thread should have a recognizable name for debugging."""
        with patch("scheduler.scheduler.start_scheduler", side_effect=lambda: time.sleep(0.1)):
            from scheduler.scheduler import start_scheduler_thread
            t = start_scheduler_thread()
            assert t.name == "trading-scheduler"
            t.join(timeout=3)

    def test_crash_wrapper_catches_exception(self) -> None:
        """If start_scheduler() raises, the wrapper should catch it
        and send a Telegram alert — but NOT crash the main process."""
        with (
            patch(
                "scheduler.scheduler.start_scheduler",
                side_effect=RuntimeError("simulated crash"),
            ),
            patch("scheduler.scheduler.send_alert") as mock_alert,
        ):
            from scheduler.scheduler import start_scheduler_thread
            t = start_scheduler_thread()
            t.join(timeout=5)

            # Thread should be dead (crashed gracefully)
            assert not t.is_alive()
            # Telegram alert should have been called
            mock_alert.assert_called_once()
            call_arg = mock_alert.call_args[0][0]
            assert "simulated crash" in call_arg

    def test_crash_wrapper_survives_telegram_failure(self) -> None:
        """If both scheduler AND Telegram fail, the thread still
        doesn't propagate to the main process."""
        with (
            patch(
                "scheduler.scheduler.start_scheduler",
                side_effect=RuntimeError("scheduler boom"),
            ),
            patch(
                "scheduler.scheduler.send_alert",
                side_effect=ConnectionError("telegram down"),
            ),
        ):
            from scheduler.scheduler import start_scheduler_thread
            t = start_scheduler_thread()
            t.join(timeout=5)

            # Thread died but main process is fine
            assert not t.is_alive()
            # We're still here — no unhandled exception


def test_check_data_freshness_respects_DATA_DIR(monkeypatch, tmp_path: Path) -> None:
    """Railway sets DATA_DIR to the volume; health must scan that ohlcv dir."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    ohlcv = tmp_path / "ohlcv"
    ohlcv.mkdir()
    (ohlcv / "AAPL.parquet").write_bytes(b"stub")

    from scheduler.scheduler import _check_data_freshness

    assert _check_data_freshness() is True


def test_check_data_freshness_false_when_all_parquets_stale(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    ohlcv = tmp_path / "ohlcv"
    ohlcv.mkdir()
    stale = ohlcv / "AAPL.parquet"
    stale.write_bytes(b"stub")
    old = time.time() - 50 * 3600
    os.utime(stale, (old, old))

    from scheduler.scheduler import _check_data_freshness

    assert _check_data_freshness() is False
