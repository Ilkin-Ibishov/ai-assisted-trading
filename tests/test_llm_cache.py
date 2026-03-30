"""
test_llm_cache.py — Unit tests for the LLM response cache.

Tests cover cache key determinism, cache hit/miss behaviour in
_call_llm(), prompt-version and date isolation, and the backtest
cost estimator.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.base import LLMResponse
from db.db import init_db, insert_cached_response, get_cached_response
from utils.llm_cache import compute_cache_key, estimate_backtest_cost


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _seed_cache(
    db_path: Path,
    *,
    agent: str = "news_analyst",
    prompt_version: str = "news_analyst_v1",
    ticker: str = "AAPL",
    trade_date: str = "2024-03-15",
    user_prompt: str = "Analyze this ticker",
) -> str:
    """Insert a row in the cache and return the cache key used."""
    cache_key = compute_cache_key(agent, prompt_version, ticker, trade_date, user_prompt)
    insert_cached_response(
        cache_key=cache_key,
        agent=agent,
        prompt_version=prompt_version,
        ticker=ticker,
        trade_date=trade_date,
        model="claude-haiku-4-5-20251001",
        raw_response=json.dumps({"signal": 1, "confidence": 0.8}),
        input_tokens=100,
        output_tokens=50,
        db_path=db_path,
    )
    return cache_key


# ---------------------------------------------------------------------------
# Test 1 — Cache key is deterministic
# ---------------------------------------------------------------------------

def test_cache_key_is_deterministic():
    """Same inputs always produce the same SHA-256 key."""
    k1 = compute_cache_key("news_analyst", "news_analyst_v1", "AAPL", "2024-03-15", "prompt text")
    k2 = compute_cache_key("news_analyst", "news_analyst_v1", "AAPL", "2024-03-15", "prompt text")
    assert k1 == k2
    assert len(k1) == 64


# ---------------------------------------------------------------------------
# Test 2 — Different prompt version produces a different key
# ---------------------------------------------------------------------------

def test_different_prompt_version_is_cache_miss(tmp_db):
    """Seeding cache with v1 means a lookup with v2 gets a miss."""
    _seed_cache(tmp_db, prompt_version="news_analyst_v1")

    k_v2 = compute_cache_key(
        "news_analyst", "news_analyst_v2", "AAPL", "2024-03-15", "Analyze this ticker",
    )
    result = get_cached_response(k_v2, db_path=tmp_db)
    assert result is None


# ---------------------------------------------------------------------------
# Test 3 — Different date produces a different key
# ---------------------------------------------------------------------------

def test_different_date_is_cache_miss(tmp_db):
    """Seeding cache for 2024-03-15 means 2024-03-16 is a miss."""
    _seed_cache(tmp_db, trade_date="2024-03-15")

    k_other = compute_cache_key(
        "news_analyst", "news_analyst_v1", "AAPL", "2024-03-16", "Analyze this ticker",
    )
    result = get_cached_response(k_other, db_path=tmp_db)
    assert result is None


# ---------------------------------------------------------------------------
# Test 4 — Cache miss makes API call
# ---------------------------------------------------------------------------

def test_cache_miss_makes_api_call(tmp_db, mock_llm_response):
    """When the cache is empty, _call_llm() must hit the real API."""
    from agents.llm_provider.base_llm import LLMCallResult
    from agents.news_analyst import NewsAnalyst

    agent = NewsAnalyst.__new__(NewsAnalyst)
    agent.agent_name = "news_analyst"
    agent._cfg = {
        "models": {"analyst": "claude-haiku-4-5-20251001"},
        "prompts": {"news_analyst": "news_analyst_v1"},
    }
    agent._use_cache = True
    agent._backtest_mode = False
    agent._db_path = None
    agent._backtest_run_id = None

    fake_result = LLMCallResult(
        raw_text='{"signal":1,"confidence":0.8}',
        input_tokens=100,
        output_tokens=50,
        latency_ms=200,
        model="claude-haiku-4-5-20251001",
        provider="anthropic",
    )
    mock_provider = MagicMock()
    mock_provider.call.return_value = fake_result

    with (
        patch("agents.base.get_provider", return_value=mock_provider),
        patch("agents.base.insert_agent_call", return_value=1),
        patch("agents.base.append_to_daily_log"),
        patch("agents.base.get_cached_response", return_value=None),
        patch("agents.base.insert_cached_response") as mock_store,
    ):
        result = agent._call_llm(
            system_prompt="system",
            user_prompt="Analyze this ticker",
            model="claude-haiku-4-5-20251001",
            prompt_version="news_analyst_v1",
            ticker="AAPL",
            trade_date="2024-03-15",
        )

    mock_provider.call.assert_called_once()
    mock_store.assert_called_once()
    assert result.cost_usd > 0


# ---------------------------------------------------------------------------
# Test 5 — Cache hit skips API call
# ---------------------------------------------------------------------------

def test_cache_hit_skips_api_call(tmp_db, mock_llm_response):
    """When the cache has a matching response, API should NOT be called."""
    from agents.news_analyst import NewsAnalyst

    cached_row = {
        "raw_response": '{"signal":1,"confidence":0.8}',
        "input_tokens": 100,
        "output_tokens": 50,
    }

    agent = NewsAnalyst.__new__(NewsAnalyst)
    agent.agent_name = "news_analyst"
    agent._cfg = {
        "models": {"analyst": "claude-haiku-4-5-20251001"},
        "prompts": {"news_analyst": "news_analyst_v1"},
    }
    agent._use_cache = True
    agent._backtest_mode = False
    agent._db_path = None
    agent._backtest_run_id = None

    mock_provider = MagicMock()

    with (
        patch("agents.base.get_provider", return_value=mock_provider),
        patch("agents.base.insert_agent_call", return_value=1),
        patch("agents.base.append_to_daily_log"),
        patch("agents.base.get_cached_response", return_value=cached_row),
    ):
        result = agent._call_llm(
            system_prompt="system",
            user_prompt="Analyze this ticker",
            model="claude-haiku-4-5-20251001",
            prompt_version="news_analyst_v1",
            ticker="AAPL",
            trade_date="2024-03-15",
        )

    mock_provider.call.assert_not_called()
    assert result.cost_usd == 0.0
    assert result.latency_ms == 0


# ---------------------------------------------------------------------------
# Test 6 — estimate_backtest_cost returns valid dict
# ---------------------------------------------------------------------------

def test_estimate_backtest_cost_returns_dict(tmp_db):
    """Cost estimator should return a dict with all required keys."""
    with (
        patch("utils.llm_cache.load_config") as mock_cfg,
        patch("utils.llm_cache._count_cached_combinations", return_value=0),
    ):
        mock_cfg.return_value = {
            "backtest": {
                "train_start": "2018-01-01", "train_end": "2021-12-31",
                "validate_start": "2022-01-01", "validate_end": "2023-12-31",
                "test_start": "2024-01-01", "test_end": "2024-12-31",
            },
            "universe": {"tickers": ["AAPL", "MSFT"]},
            "backtest_models": {
                "analyst": "gemini-2.5-flash",
                "researcher": "gemini-2.5-flash",
                "trader": "gemini-2.5-flash",
            },
        }
        result = estimate_backtest_cost("validate")

    required_keys = {
        "trading_days", "tickers", "total_combinations",
        "cached_combinations", "uncached_combinations",
        "estimated_cost_usd", "estimated_minutes",
    }
    assert required_keys.issubset(result.keys())
    assert result["estimated_cost_usd"] > 0
    assert result["trading_days"] > 0
    assert result["uncached_combinations"] > 0
