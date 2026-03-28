"""
telegram_bot.py — Telegram alert dispatcher for the AI-assisted trading system.

Public API:
    send_alert(message, level="INFO") -> bool

Levels and their emojis:
    INFO     → ℹ️
    WARNING  → ⚠️
    ERROR    → 🔴
    CRITICAL → 🚨
    TRADE    → 📈
    PROFIT   → 💰
    LOSS     → 📉

Design constraints:
  - Never raises — all paths return True/False
  - If TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing → log WARNING + return False
  - 10-second network timeout; 12-second hard ceiling via ThreadPoolExecutor
  - Rate limit: same message (first 50 chars + level) suppressed for 300 seconds
  - Uses python-telegram-bot >= 20.0 (async) inside an isolated thread event loop
    so it works safely from both sync (scheduler/executor) and async (FastAPI) callers
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import time

import telegram

from config.loader import load_config

log = logging.getLogger(__name__)

_EMOJI: dict[str, str] = {
    "INFO":     "ℹ️",
    "WARNING":  "⚠️",
    "ERROR":    "🔴",
    "CRITICAL": "🚨",
    "TRADE":    "📈",
    "PROFIT":   "💰",
    "LOSS":     "📉",
}

# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

_last_sent: dict[str, float] = {}   # message_key → monotonic timestamp
_RATE_LIMIT_SECONDS: int = 300      # 5 minutes


def _rate_key(message: str, level: str) -> str:
    """Build a deduplication key from level + first 50 chars of message."""
    return f"{level.upper()}:{message[:50]}"


# ---------------------------------------------------------------------------
# Async send helper (runs inside isolated thread)
# ---------------------------------------------------------------------------


async def _async_send(token: str, chat_id: str, text: str) -> bool:
    """Send *text* to *chat_id* using the Telegram Bot API.

    Uses asyncio.wait_for with a 10-second timeout so the caller is never
    blocked for more than 12 seconds (10s telegram + 2s overhead).
    """
    async with telegram.Bot(token=token) as bot:
        await asyncio.wait_for(
            bot.send_message(chat_id=chat_id, text=text),
            timeout=10.0,
        )
    return True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def send_alert(message: str, level: str = "INFO") -> bool:
    """Send a Telegram alert message.

    Args:
        message: Alert body text (emoji prepended automatically).
        level:   One of INFO / WARNING / ERROR / CRITICAL / TRADE / PROFIT / LOSS.

    Returns:
        True if the message was sent (or rate-limited — not a failure).
        False if configuration is missing or an error occurred.
        Never raises.
    """
    # --- Rate limit check ---
    key = _rate_key(message, level)
    now = time.monotonic()
    if key in _last_sent and now - _last_sent[key] < _RATE_LIMIT_SECONDS:
        log.debug("Telegram rate limit: suppressing duplicate alert (key=%s)", key)
        return True  # Treat as success so callers don't log spurious warnings
    _last_sent[key] = now

    # --- Config gate ---
    try:
        cfg = load_config()
        if not cfg.get("telegram", {}).get("enabled", True):
            log.debug("Telegram alerts disabled in config")
            return False
    except Exception as exc:
        log.debug("Could not load config for telegram check: %s — proceeding", exc)

    # --- Env vars ---
    token   = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        log.warning(
            "Telegram: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set — skipping alert"
        )
        return False

    # --- Build message ---
    emoji    = _EMOJI.get(level.upper(), "ℹ️")
    full_msg = f"{emoji} {message}"

    # --- Send (isolated thread event loop — safe from both sync and async callers) ---
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(asyncio.run, _async_send(token, chat_id, full_msg))
            return future.result(timeout=12)
    except Exception as exc:
        log.warning("send_alert failed: %s", exc)
        return False
