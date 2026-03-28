"""
test_tiingo.py — Tests for Tiingo News API integration.

Tests cover:
- Field mapping to internal schema
- Timezone conversion (UTC → ET)
- Time window filtering (lookahead safety)
- API error handling → returns empty list
- Missing API key → returns empty list
- Cache read/write with Tiingo data
- Provider dispatch (tiingo vs yfinance)
- Fallback window also dispatches to Tiingo
- Word truncation at fetch level
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from pipeline.pipeline import _fetch_tiingo_news, fetch_news_for_day

ET = ZoneInfo("America/New_York")

# ---------------------------------------------------------------------------
# Sample Tiingo API response
# ---------------------------------------------------------------------------

SAMPLE_TIINGO_RESPONSE = [
    {
        "id": 12345,
        "title": "Apple Reports Record Revenue in Q4",
        "url": "https://example.com/apple-q4",
        "source": "Reuters",
        "publishedDate": "2022-01-15T07:30:00+00:00",
        "tickers": ["AAPL", "MSFT"],
        "description": "Apple Inc reported record quarterly revenue driven by strong iPhone sales.",
    },
    {
        "id": 12346,
        "title": "AAPL: Analyst Upgrades Target Price",
        "url": "https://example.com/aapl-upgrade",
        "source": "Bloomberg",
        "publishedDate": "2022-01-15T08:15:00+00:00",
        "tickers": ["AAPL"],
        "description": "Several analysts raised their price targets for Apple following the earnings beat.",
    },
    {
        "id": 12347,
        "title": "After-Hours Article Should Be Filtered",
        "url": "https://example.com/after-hours",
        "source": "CNBC",
        "publishedDate": "2022-01-15T18:00:00+00:00",
        "tickers": ["AAPL"],
        "description": "This article is after market open and should be excluded.",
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


# ---------------------------------------------------------------------------
# Field mapping tests
# ---------------------------------------------------------------------------

INTERNAL_SCHEMA_FIELDS = {"headline", "summary", "url", "author", "created_at", "symbols"}


def test_tiingo_field_mapping(monkeypatch):
    """Tiingo fields map to exact internal schema: headline, summary, url, author, created_at, symbols."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_TIINGO_RESPONSE[:2])
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    assert len(articles) == 2
    for article in articles:
        assert set(article.keys()) == INTERNAL_SCHEMA_FIELDS


def test_tiingo_source_maps_to_author(monkeypatch):
    """Tiingo 'source' field must map to internal 'author' (not 'source')."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_TIINGO_RESPONSE[:1])
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    assert articles[0]["author"] == "Reuters"
    assert "source" not in articles[0]


def test_tiingo_tickers_maps_to_symbols(monkeypatch):
    """Tiingo 'tickers' array maps to internal 'symbols'."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_TIINGO_RESPONSE[:1])
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    assert articles[0]["symbols"] == ["AAPL", "MSFT"]


def test_tiingo_headline_and_summary(monkeypatch):
    """Tiingo title→headline, description→summary."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_TIINGO_RESPONSE[:1])
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    assert articles[0]["headline"] == "Apple Reports Record Revenue in Q4"
    assert "record quarterly revenue" in articles[0]["summary"]


# ---------------------------------------------------------------------------
# Timezone and window filtering tests
# ---------------------------------------------------------------------------


def test_tiingo_timezone_conversion_to_et(monkeypatch):
    """publishedDate in UTC is converted to ET in created_at."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(SAMPLE_TIINGO_RESPONSE[:1])
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    created_dt = datetime.fromisoformat(articles[0]["created_at"])
    assert created_dt.tzinfo is not None
    created_et = created_dt.astimezone(ET)
    assert created_et < datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)


def test_tiingo_filters_articles_outside_window(monkeypatch):
    """Articles after 09:30 ET are excluded (lookahead safety)."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        # Include the after-hours article (index 2) that should be filtered
        mock_get.return_value = _make_mock_response(SAMPLE_TIINGO_RESPONSE)
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    # Only 2 of 3 articles should pass the time window filter
    assert len(articles) == 2
    for a in articles:
        assert "After-Hours" not in a["headline"]


# ---------------------------------------------------------------------------
# Error handling tests
# ---------------------------------------------------------------------------


def test_tiingo_missing_api_key_returns_empty(monkeypatch):
    """Missing TIINGO_API_KEY → returns empty list, no crash."""
    monkeypatch.delenv("TIINGO_API_KEY", raising=False)

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)
    assert articles == []


def test_tiingo_api_error_returns_empty(monkeypatch):
    """HTTP error from Tiingo API → returns empty list."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")
    import requests as req

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(
            status_code=500,
            raise_for_status_exc=req.HTTPError("500 Server Error"),
        )
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    assert articles == []


def test_tiingo_empty_response_returns_empty(monkeypatch):
    """Tiingo returns empty array → returns empty list."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response([])
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    assert articles == []


# ---------------------------------------------------------------------------
# Word truncation test
# ---------------------------------------------------------------------------


def test_tiingo_word_truncation(monkeypatch):
    """Articles with >max_words in description are truncated at fetch level."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    long_description = " ".join(["word"] * 600)
    tiingo_article = [{
        "title": "Long Article",
        "url": "https://example.com/long",
        "source": "Reuters",
        "publishedDate": "2022-01-15T07:30:00+00:00",
        "tickers": ["AAPL"],
        "description": long_description,
    }]

    window_start = datetime(2022, 1, 15, 0, 0, 0, tzinfo=ET)
    window_end = datetime(2022, 1, 15, 9, 30, 0, tzinfo=ET)

    with patch("pipeline.pipeline.requests.get") as mock_get, \
         patch("pipeline.pipeline.time.sleep"):
        mock_get.return_value = _make_mock_response(tiingo_article)
        articles = _fetch_tiingo_news("AAPL", window_start, window_end, 500)

    word_count = len(articles[0]["summary"].split())
    assert word_count <= 500


# ---------------------------------------------------------------------------
# Provider dispatch tests
# ---------------------------------------------------------------------------


def test_provider_dispatch_selects_tiingo(monkeypatch, tmp_path):
    """When news_provider='tiingo', fetch_news_for_day dispatches to _fetch_tiingo_news."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    with patch("pipeline.pipeline._fetch_tiingo_news", return_value=[]) as mock_tiingo, \
         patch("pipeline.pipeline._fetch_yfinance_news") as mock_yf, \
         patch("pipeline.pipeline.load_config") as mock_cfg:
        mock_cfg.return_value = {
            "data": {
                "news_provider": "tiingo",
                "news_articles_per_ticker": 10,
                "news_fallback_hours": 48,
                "max_article_words": 500,
                "news_filters": {"relevance_enabled": False, "empty_summary_min_words": 0, "dedup_enabled": False, "dedup_threshold": 0.6},
            },
        }
        fetch_news_for_day("AAPL", "2022-01-15", use_cache=False)

    assert mock_tiingo.call_count >= 1
    mock_yf.assert_not_called()


def test_provider_dispatch_selects_yfinance(monkeypatch):
    """When news_provider='yfinance', fetch_news_for_day dispatches to _fetch_yfinance_news."""
    with patch("pipeline.pipeline._fetch_yfinance_news", return_value=[]) as mock_yf, \
         patch("pipeline.pipeline._fetch_tiingo_news") as mock_tiingo, \
         patch("pipeline.pipeline.load_config") as mock_cfg:
        mock_cfg.return_value = {
            "data": {
                "news_provider": "yfinance",
                "news_articles_per_ticker": 10,
                "news_fallback_hours": 48,
                "max_article_words": 500,
                "news_filters": {"relevance_enabled": False, "empty_summary_min_words": 0, "dedup_enabled": False, "dedup_threshold": 0.6},
            },
        }
        fetch_news_for_day("AAPL", "2022-01-15", use_cache=False)

    assert mock_yf.call_count >= 1
    mock_tiingo.assert_not_called()


def test_provider_dispatch_default_is_yfinance(monkeypatch):
    """When news_provider is not set, defaults to yfinance."""
    with patch("pipeline.pipeline._fetch_yfinance_news", return_value=[]) as mock_yf, \
         patch("pipeline.pipeline._fetch_tiingo_news") as mock_tiingo, \
         patch("pipeline.pipeline.load_config") as mock_cfg:
        mock_cfg.return_value = {
            "data": {
                "news_articles_per_ticker": 10,
                "news_fallback_hours": 48,
                "max_article_words": 500,
                "news_filters": {"relevance_enabled": False, "empty_summary_min_words": 0, "dedup_enabled": False, "dedup_threshold": 0.6},
            },
        }
        fetch_news_for_day("AAPL", "2022-01-15", use_cache=False)

    assert mock_yf.call_count >= 1
    mock_tiingo.assert_not_called()


def test_fallback_window_also_uses_tiingo(monkeypatch):
    """When primary fetch returns <2 articles, fallback also dispatches to Tiingo."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    call_count = {"n": 0}

    def _fake_tiingo(*args, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return [{"headline": "one", "summary": "", "url": "", "author": "", "created_at": "", "symbols": []}]
        return [
            {"headline": "one", "summary": "", "url": "", "author": "", "created_at": "", "symbols": []},
            {"headline": "two", "summary": "", "url": "", "author": "", "created_at": "", "symbols": []},
        ]

    with patch("pipeline.pipeline._fetch_tiingo_news", side_effect=_fake_tiingo) as mock_tiingo, \
         patch("pipeline.pipeline._fetch_yfinance_news") as mock_yf, \
         patch("pipeline.pipeline.load_config") as mock_cfg:
        mock_cfg.return_value = {
            "data": {
                "news_provider": "tiingo",
                "news_articles_per_ticker": 10,
                "news_fallback_hours": 48,
                "max_article_words": 500,
                "news_filters": {"relevance_enabled": False, "empty_summary_min_words": 0, "dedup_enabled": False, "dedup_threshold": 0.6},
            },
        }
        result = fetch_news_for_day("AAPL", "2022-01-15", use_cache=False)

    # Tiingo should be called twice (primary + fallback)
    assert mock_tiingo.call_count == 2
    mock_yf.assert_not_called()
    assert len(result) == 2


# ---------------------------------------------------------------------------
# Cache integration test
# ---------------------------------------------------------------------------


def test_tiingo_articles_cached_and_reloaded(monkeypatch, tmp_path):
    """Tiingo-fetched articles are cached and subsequent calls use cache."""
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")

    cached_articles = [
        {
            "headline": "Apple Reports Record Revenue",
            "summary": "Strong iPhone sales drove revenue to new quarterly highs exceeding analyst expectations across all product categories.",
            "url": "https://example.com/apple",
            "author": "Reuters",
            "created_at": "2022-01-15T02:30:00-05:00",
            "symbols": ["AAPL"],
        },
    ]

    cache_dir = tmp_path / "AAPL"
    cache_dir.mkdir()
    cache_file = cache_dir / "2022-01-15.json"
    cache_file.write_text(json.dumps(cached_articles), encoding="utf-8")

    with patch("pipeline.pipeline.NEWS_CACHE_DIR", tmp_path), \
         patch("pipeline.pipeline.load_config") as mock_cfg:
        mock_cfg.return_value = {
            "data": {
                "news_provider": "tiingo",
                "news_articles_per_ticker": 10,
                "news_fallback_hours": 48,
                "max_article_words": 500,
                "news_filters": {"relevance_enabled": True, "empty_summary_min_words": 10, "dedup_enabled": True, "dedup_threshold": 0.6},
            },
        }
        result = fetch_news_for_day("AAPL", "2022-01-15", use_cache=True)

    assert len(result) == 1
    assert result[0]["author"] == "Reuters"
    assert set(result[0].keys()) == INTERNAL_SCHEMA_FIELDS
