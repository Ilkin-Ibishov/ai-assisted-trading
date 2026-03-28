"""
test_finnhub.py — Tests for Finnhub Company News API integration.

Tests cover:
- Field mapping to internal schema (6 fields)
- UNIX timestamp → ET timezone conversion
- Client-side time window filtering (lookahead safety — CRITICAL)
- API error handling → returns empty list
- Missing API key → returns empty list
- 429 rate-limit retry
- Provider dispatch (finnhub selected when configured)
- Fallback window also dispatches to Finnhub
- Word truncation at fetch level
- Empty API response
- Comma-separated related → symbols list
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from pipeline.pipeline import _fetch_finnhub_news, fetch_news_for_day

ET = ZoneInfo("America/New_York")

# ---------------------------------------------------------------------------
# Sample Finnhub API response
# ---------------------------------------------------------------------------

# 2022-01-15 07:30 UTC = 02:30 ET (pre-market, inside window)
_TS_0730_UTC = int(datetime(2022, 1, 15, 7, 30, 0, tzinfo=timezone.utc).timestamp())
# 2022-01-15 08:15 UTC = 03:15 ET (pre-market, inside window)
_TS_0815_UTC = int(datetime(2022, 1, 15, 8, 15, 0, tzinfo=timezone.utc).timestamp())
# 2022-01-15 15:00 UTC = 10:00 ET (after market open, OUTSIDE window)
_TS_1500_UTC = int(datetime(2022, 1, 15, 15, 0, 0, tzinfo=timezone.utc).timestamp())

SAMPLE_FINNHUB_RESPONSE = [
    {
        "category": "company",
        "datetime": _TS_0730_UTC,
        "headline": "Apple Reports Record Revenue in Q4",
        "id": 99001,
        "image": "https://example.com/img1.jpg",
        "related": "AAPL,MSFT",
        "source": "Reuters",
        "summary": "Apple Inc reported record quarterly revenue driven by strong iPhone sales.",
        "url": "https://example.com/apple-q4",
    },
    {
        "category": "company",
        "datetime": _TS_0815_UTC,
        "headline": "AAPL: Analyst Upgrades Target Price",
        "id": 99002,
        "image": "https://example.com/img2.jpg",
        "related": "AAPL",
        "source": "Bloomberg",
        "summary": "Several analysts raised their price targets for Apple following the earnings beat.",
        "url": "https://example.com/aapl-upgrade",
    },
    {
        "category": "company",
        "datetime": _TS_1500_UTC,
        "headline": "After-Hours Article Should Be Filtered",
        "id": 99003,
        "image": "https://example.com/img3.jpg",
        "related": "AAPL",
        "source": "CNBC",
        "summary": "This article is after market open and should be excluded.",
        "url": "https://example.com/after-hours",
    },
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_mock_response(
    json_data: list[dict] | None = None,
    status_code: int = 200,
    raise_for_status_exc: Exception | None = None,
) -> MagicMock:
    """Build a mock requests.Response."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data if json_data is not None else []
    if raise_for_status_exc:
        resp.raise_for_status.side_effect = raise_for_status_exc
    return resp


INTERNAL_SCHEMA_FIELDS = {"headline", "summary", "url", "author", "created_at", "symbols"}


# ---------------------------------------------------------------------------
# Field mapping tests
# ---------------------------------------------------------------------------


def test_finnhub_returns_correct_schema(monkeypatch):
    """Finnhub fields map to exact internal schema: headline, summary, url, author, created_at, symbols."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_FINNHUB_RESPONSE[:2])
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    assert len(articles) == 2
    for article in articles:
        assert set(article.keys()) == INTERNAL_SCHEMA_FIELDS


def test_finnhub_source_maps_to_author(monkeypatch):
    """Finnhub 'source' field must map to internal 'author' (not 'source')."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_FINNHUB_RESPONSE[:1])
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    assert articles[0]["author"] == "Reuters"
    assert "source" not in articles[0]


def test_finnhub_related_string_to_symbols_list(monkeypatch):
    """Finnhub 'related' comma-separated string maps to symbols list."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_FINNHUB_RESPONSE[:1])
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    # First article has related="AAPL,MSFT"
    assert articles[0]["symbols"] == ["AAPL", "MSFT"]


def test_finnhub_headline_and_summary(monkeypatch):
    """Finnhub headline→headline, summary→summary."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_FINNHUB_RESPONSE[:1])
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    assert articles[0]["headline"] == "Apple Reports Record Revenue in Q4"
    assert "record quarterly revenue" in articles[0]["summary"]


# ---------------------------------------------------------------------------
# Timezone and window filtering tests
# ---------------------------------------------------------------------------


def test_finnhub_unix_timestamp_to_et_iso(monkeypatch):
    """UNIX timestamp is converted to ET timezone in created_at (ISO8601)."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_FINNHUB_RESPONSE[:1])
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    created_dt = datetime.fromisoformat(articles[0]["created_at"])
    assert created_dt.tzinfo is not None
    created_et = created_dt.astimezone(ET)
    # 07:30 UTC on Jan 15 = 02:30 ET (EST = UTC-5)
    assert created_et.hour == 2
    assert created_et.minute == 30


def test_finnhub_filters_articles_after_market_open(monkeypatch):
    """Articles after 09:30 ET are excluded (lookahead safety) — CRITICAL."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        # All 3 articles: 02:30 ET, 03:15 ET, 10:00 ET
        mock_get.return_value = _make_mock_response(SAMPLE_FINNHUB_RESPONSE)
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    # Only 2 of 3 should pass — the 10:00 ET article must be filtered
    assert len(articles) == 2
    for a in articles:
        assert "After-Hours" not in a["headline"]


# ---------------------------------------------------------------------------
# Error handling tests
# ---------------------------------------------------------------------------


def test_finnhub_missing_api_key_returns_empty(monkeypatch):
    """Missing FINNHUB_API_KEY → returns empty list, no crash."""
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)
    assert articles == []


def test_finnhub_network_error_returns_empty(monkeypatch):
    """HTTP error from Finnhub API → returns empty list."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")
    import requests as req

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(
            status_code=500,
            raise_for_status_exc=req.HTTPError("500 Server Error"),
        )
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    assert articles == []


def test_finnhub_429_retries_once(monkeypatch):
    """429 on first attempt triggers retry; second attempt succeeds."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    rate_limited_resp = _make_mock_response(status_code=429)
    success_resp = _make_mock_response(SAMPLE_FINNHUB_RESPONSE[:1])

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.side_effect = [rate_limited_resp, success_resp]
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    assert len(articles) == 1
    assert articles[0]["headline"] == "Apple Reports Record Revenue in Q4"


def test_finnhub_empty_response_returns_empty(monkeypatch):
    """Finnhub returns empty array → returns empty list."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response([])
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    assert articles == []


# ---------------------------------------------------------------------------
# Word truncation test
# ---------------------------------------------------------------------------


def test_finnhub_word_truncation(monkeypatch):
    """Articles with >max_words in summary are truncated at fetch level."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    long_summary = " ".join(["word"] * 600)
    finnhub_article = [{
        "category": "company",
        "datetime": _TS_0730_UTC,
        "headline": "Long Article",
        "id": 99999,
        "image": "",
        "related": "AAPL",
        "source": "Reuters",
        "summary": long_summary,
        "url": "https://example.com/long",
    }]

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(finnhub_article)
        articles = _fetch_finnhub_news("AAPL", window_start, window_end, 500)

    word_count = len(articles[0]["summary"].split())
    assert word_count <= 500


# ---------------------------------------------------------------------------
# Provider dispatch tests
# ---------------------------------------------------------------------------


def test_finnhub_dispatch_called_when_configured(monkeypatch):
    """When news_provider='finnhub', fetch_news_for_day dispatches to _fetch_finnhub_news."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    with patch("pipeline.pipeline._fetch_finnhub_news", return_value=[]) as mock_fh, \
         patch("pipeline.pipeline._fetch_tiingo_news") as mock_ti, \
         patch("pipeline.pipeline._fetch_yfinance_news") as mock_yf, \
         patch("pipeline.pipeline.load_config") as mock_cfg:
        mock_cfg.return_value = {
            "data": {
                "news_provider": "finnhub",
                "news_articles_per_ticker": 10,
                "news_fallback_hours": 48,
                "max_article_words": 500,
                "news_filters": {"relevance_enabled": False, "empty_summary_min_words": 0, "dedup_enabled": False, "dedup_threshold": 0.6},
            },
        }
        fetch_news_for_day("AAPL", "2022-01-15", use_cache=False)

    assert mock_fh.call_count >= 1
    mock_ti.assert_not_called()
    mock_yf.assert_not_called()


def test_fallback_window_uses_finnhub_when_configured(monkeypatch):
    """When primary fetch returns <2 articles, fallback also dispatches to Finnhub."""
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")

    call_count = {"n": 0}

    def _fake_finnhub(*args, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return [{"headline": "one", "summary": "", "url": "", "author": "", "created_at": "", "symbols": []}]
        return [
            {"headline": "one", "summary": "", "url": "", "author": "", "created_at": "", "symbols": []},
            {"headline": "two", "summary": "", "url": "", "author": "", "created_at": "", "symbols": []},
        ]

    with patch("pipeline.pipeline._fetch_finnhub_news", side_effect=_fake_finnhub) as mock_fh, \
         patch("pipeline.pipeline._fetch_tiingo_news") as mock_ti, \
         patch("pipeline.pipeline._fetch_yfinance_news") as mock_yf, \
         patch("pipeline.pipeline.load_config") as mock_cfg:
        mock_cfg.return_value = {
            "data": {
                "news_provider": "finnhub",
                "news_articles_per_ticker": 10,
                "news_fallback_hours": 48,
                "max_article_words": 500,
                "news_filters": {"relevance_enabled": False, "empty_summary_min_words": 0, "dedup_enabled": False, "dedup_threshold": 0.6},
            },
        }
        result = fetch_news_for_day("AAPL", "2022-01-15", use_cache=False)

    # Finnhub should be called twice (primary + fallback)
    assert mock_fh.call_count == 2
    mock_ti.assert_not_called()
    mock_yf.assert_not_called()
    assert len(result) == 2
