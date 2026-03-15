"""
test_pipeline.py — Lookahead safety and pipeline integrity tests.

THESE ARE THE MOST CRITICAL TESTS IN THE PROJECT.
If any lookahead test fails, every backtest result is invalid.

No mocking for lookahead tests — they use the real sample_snapshot fixture.
Only test_news_fetch_without_alpaca_keys_returns_empty_list uses mocking.
"""

from __future__ import annotations

import math
import os
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

TRADE_DATE = "2024-03-15"
ET = ZoneInfo("America/New_York")
MARKET_OPEN = datetime(2024, 3, 15, 9, 30, 0, tzinfo=ET)


# ---------------------------------------------------------------------------
# Lookahead safety tests (no mocking)
# ---------------------------------------------------------------------------


def test_no_lookahead_in_ohlcv_today(sample_snapshot):
    assert sample_snapshot["ohlcv_today"]["date"] < TRADE_DATE


def test_no_lookahead_in_5d_window(sample_snapshot):
    for row in sample_snapshot["ohlcv_5d"]:
        assert row["date"] < TRADE_DATE, (
            f"Lookahead violation in ohlcv_5d: {row['date']} >= {TRADE_DATE}"
        )


def test_no_lookahead_in_20d_window(sample_snapshot):
    for row in sample_snapshot["ohlcv_20d"]:
        assert row["date"] < TRADE_DATE, (
            f"Lookahead violation in ohlcv_20d: {row['date']} >= {TRADE_DATE}"
        )


def test_news_articles_before_market_open(sample_news):
    for article in sample_news:
        created_str = article["created_at"]
        created_dt = datetime.fromisoformat(created_str)
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=ZoneInfo("UTC"))
        created_et = created_dt.astimezone(ET)
        assert created_et < MARKET_OPEN, (
            f"News timestamp {created_et} is at or after market open {MARKET_OPEN}"
        )


# ---------------------------------------------------------------------------
# Snapshot structure tests
# ---------------------------------------------------------------------------


def test_snapshot_has_all_required_keys(sample_snapshot):
    required = {"ticker", "trade_date", "ohlcv_today", "ohlcv_5d", "ohlcv_20d", "news"}
    missing = required - set(sample_snapshot.keys())
    assert not missing, f"Missing snapshot keys: {missing}"


def test_ohlcv_today_has_all_price_fields(sample_snapshot):
    ohlcv = sample_snapshot["ohlcv_today"]
    required_fields = {"date", "open", "high", "low", "close", "volume"}
    missing = required_fields - set(ohlcv.keys())
    assert not missing, f"Missing ohlcv_today fields: {missing}"

    for field in ("open", "high", "low", "close", "volume"):
        val = ohlcv[field]
        assert val is not None, f"ohlcv_today['{field}'] is None"
        assert not (isinstance(val, float) and math.isnan(val)), (
            f"ohlcv_today['{field}'] is NaN"
        )


def test_ohlcv_5d_has_five_rows(sample_snapshot):
    assert len(sample_snapshot["ohlcv_5d"]) == 5


# ---------------------------------------------------------------------------
# News fetch degradation test (mocked)
# ---------------------------------------------------------------------------


def test_news_fetch_without_alpaca_keys_returns_empty_list(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_SECRET_KEY", raising=False)

    mock_ticker = MagicMock()
    mock_ticker.news = []

    with patch("pipeline.pipeline.yf.Ticker", return_value=mock_ticker):
        from pipeline.pipeline import fetch_news_for_day

        result = fetch_news_for_day("AAPL", "2024-03-15", use_cache=False)

    assert isinstance(result, list)
    assert len(result) == 0
