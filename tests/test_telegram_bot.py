"""
tests/test_telegram_bot.py — Unit tests for utils/telegram_bot.py

All tests mock telegram.Bot so no real network calls are ever made.
The module-level _last_sent dict is cleared before each test via monkeypatch
to prevent rate-limit state from leaking between tests.
"""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _clear_rate_limit() -> None:
    """Clear in-memory rate-limit state between tests."""
    import utils.telegram_bot as tb
    tb._last_sent.clear()


@pytest.fixture(autouse=True)
def reset_rate_limit():
    """Auto-applied fixture: wipe _last_sent before every test."""
    _clear_rate_limit()
    yield
    _clear_rate_limit()


def _make_bot_mock() -> MagicMock:
    """Return a mock telegram.Bot whose send_message is an AsyncMock."""
    bot_instance = MagicMock()
    bot_instance.send_message = AsyncMock(return_value=MagicMock())
    # Support async context manager (async with telegram.Bot(...) as bot:)
    bot_instance.__aenter__ = AsyncMock(return_value=bot_instance)
    bot_instance.__aexit__ = AsyncMock(return_value=False)
    return bot_instance


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_send_alert_missing_token_returns_false(monkeypatch):
    """send_alert returns False (not raises) when TELEGRAM_BOT_TOKEN is absent."""
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")

    from utils.telegram_bot import send_alert
    result = send_alert("Hello", level="INFO")

    assert result is False


def test_send_alert_missing_chat_id_returns_false(monkeypatch):
    """send_alert returns False (not raises) when TELEGRAM_CHAT_ID is absent."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

    from utils.telegram_bot import send_alert
    result = send_alert("Hello", level="INFO")

    assert result is False


def test_send_alert_prepends_correct_emoji(monkeypatch):
    """CRITICAL level prepends 🚨 to the message."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")

    bot_mock = _make_bot_mock()
    captured_texts: list[str] = []

    async def fake_send(chat_id, text, **kwargs):
        captured_texts.append(text)
        return MagicMock()

    bot_mock.send_message = fake_send

    with patch("utils.telegram_bot.telegram.Bot", return_value=bot_mock):
        from utils.telegram_bot import send_alert
        result = send_alert("Kill switch fired", level="CRITICAL")

    assert result is True
    assert len(captured_texts) == 1
    assert captured_texts[0].startswith("🚨")


def test_send_alert_network_failure_returns_false(monkeypatch):
    """send_alert returns False (not raises) when bot.send_message raises."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")

    bot_mock = _make_bot_mock()
    bot_mock.send_message = AsyncMock(side_effect=Exception("Network unreachable"))

    with patch("utils.telegram_bot.telegram.Bot", return_value=bot_mock):
        from utils.telegram_bot import send_alert
        result = send_alert("Some message", level="INFO")

    assert result is False


def test_all_levels_have_emoji(monkeypatch):
    """Every documented level prepends the correct emoji."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")

    expected = {
        "INFO":     "ℹ️",
        "WARNING":  "⚠️",
        "ERROR":    "🔴",
        "CRITICAL": "🚨",
        "TRADE":    "📈",
        "PROFIT":   "💰",
        "LOSS":     "📉",
    }

    import utils.telegram_bot as tb

    for level, emoji in expected.items():
        _clear_rate_limit()   # avoid rate-limit suppression across iterations
        captured: list[str] = []

        async def fake_send(chat_id, text, **kwargs):
            captured.append(text)
            return MagicMock()

        bot_mock = _make_bot_mock()
        bot_mock.send_message = fake_send

        with patch("utils.telegram_bot.telegram.Bot", return_value=bot_mock):
            result = tb.send_alert(f"Test message for {level}", level=level)

        assert result is True, f"send_alert returned False for level={level}"
        assert len(captured) == 1, f"Expected 1 send for level={level}, got {len(captured)}"
        assert captured[0].startswith(emoji), (
            f"Level {level}: expected '{emoji}' prefix, got '{captured[0][:4]}'"
        )


def test_send_alert_rate_limited_suppresses_duplicate(monkeypatch):
    """Sending the same message twice within 5 seconds triggers rate limit on second call.

    The bot should be called exactly once; the second call returns True (not False)
    so callers don't treat suppression as a failure.
    """
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")

    bot_mock = _make_bot_mock()
    send_count = {"n": 0}

    async def counting_send(chat_id, text, **kwargs):
        send_count["n"] += 1
        return MagicMock()

    bot_mock.send_message = counting_send

    with patch("utils.telegram_bot.telegram.Bot", return_value=bot_mock):
        from utils.telegram_bot import send_alert

        result1 = send_alert("Stop-loss triggered at $150.00", level="LOSS")
        result2 = send_alert("Stop-loss triggered at $150.00", level="LOSS")

    assert result1 is True
    assert result2 is True           # suppressed but not a failure
    assert send_count["n"] == 1      # bot called exactly once
