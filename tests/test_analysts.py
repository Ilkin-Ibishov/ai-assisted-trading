"""
test_analysts.py — Unit tests for technical, news, and fundamentals analyst agents.

All LLM calls are mocked via mock_llm_response fixture + patch.object.
yfinance calls are mocked where needed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.technical_analyst import TechnicalAnalyst
from agents.news_analyst import NewsAnalyst
from agents.fundamentals_analyst import FundamentalsAnalyst


# ═══════════════════════════════════════════════════════════════
# TECHNICAL ANALYST — indicator computation (no LLM, no instance)
# ═══════════════════════════════════════════════════════════════

_EXPECTED_KEYS = {
    "rsi", "rsi_slope", "ema9", "ema21", "ema_relation", "ema_distance_pct",
    "sma50", "sma200", "golden_cross", "atr_pct", "bb_pct",
    "volume_ratio", "volume_state", "regime",
    "close", "prev_close", "price_change_1d", "price_change_5d",
    "high_20d", "low_20d", "data_points",
}


def test_compute_indicators_returns_no_pandas_objects(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    for key, val in indicators.items():
        assert not isinstance(val, (pd.Series, pd.DataFrame)), (
            f"Indicator '{key}' is a pandas object — must be a scalar"
        )


def test_compute_indicators_has_all_required_keys(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    missing = _EXPECTED_KEYS - set(indicators.keys())
    assert not missing, f"Missing indicator keys: {missing}"


def test_compute_indicators_60_rows_produces_real_sma50_and_rsi(sample_ohlcv_df):
    assert len(sample_ohlcv_df) == 60
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)

    assert isinstance(indicators["sma50"], float), (
        f"sma50 should be float with 60 rows, got {indicators['sma50']!r}"
    )
    assert isinstance(indicators["rsi"], float), (
        f"rsi should be float with 60 rows, got {indicators['rsi']!r}"
    )
    assert 0 <= indicators["rsi"] <= 100


def test_compute_indicators_10_rows_degrades_gracefully(sample_ohlcv_df):
    df_short = sample_ohlcv_df.head(10)
    indicators = TechnicalAnalyst._compute_indicators(df_short)

    for key in _EXPECTED_KEYS:
        if key == "data_points":
            assert indicators[key] == 10
        else:
            assert indicators[key] == "N/A", (
                f"Expected 'N/A' for '{key}' with <30 rows, got {indicators[key]!r}"
            )


def test_build_user_prompt_contains_ticker_and_regime(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    baseline = TechnicalAnalyst._compute_baseline(indicators)
    prompt = TechnicalAnalyst._build_user_prompt("AAPL", "2024-03-15", indicators, "BULL", baseline)

    assert "AAPL" in prompt
    assert "BULL" in prompt


# ═══════════════════════════════════════════════════════════════
# TECHNICAL ANALYST — prompt and LLM output
# ═══════════════════════════════════════════════════════════════


def test_build_user_prompt_contains_no_dataframe_repr(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    baseline = TechnicalAnalyst._compute_baseline(indicators)
    prompt = TechnicalAnalyst._build_user_prompt("AAPL", "2024-03-15", indicators, "NEUTRAL", baseline)

    assert "DataFrame" not in prompt
    assert "Series" not in prompt


def test_analyst_output_signal_is_valid(mock_llm_response, sample_ohlcv_df):
    agent = TechnicalAnalyst()
    fake_response = mock_llm_response(json.dumps({
        "signal": 1,
        "confidence": 0.85,
        "summary": "Strong bullish signals across indicators",
        "key_fact": "Golden cross confirmed with RSI support",
        "reasoning": "SMA50 above SMA200, RSI at healthy 65 level",
    }))

    with patch.object(agent, "_call_llm", return_value=fake_response):
        result = agent.analyze("AAPL", "2024-03-15", ohlcv_df=sample_ohlcv_df)

    assert result.signal == 1
    assert isinstance(result.signal, int)


def test_analyst_output_confidence_clamped(mock_llm_response, sample_ohlcv_df):
    agent = TechnicalAnalyst()
    fake_response = mock_llm_response(json.dumps({
        "signal": 1,
        "confidence": 1.8,
        "summary": "Extreme bullish",
        "key_fact": "All indicators bullish",
        "reasoning": "Everything points up",
    }))

    with patch.object(agent, "_call_llm", return_value=fake_response):
        result = agent.analyze("AAPL", "2024-03-15", ohlcv_df=sample_ohlcv_df)

    assert result.confidence == 1.0


# ═══════════════════════════════════════════════════════════════
# TECHNICAL ANALYST — v2 indicator coverage (Step 17)
# ═══════════════════════════════════════════════════════════════


def test_compute_indicators_has_all_14_keys(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    assert set(indicators.keys()) == _EXPECTED_KEYS


def test_volume_state_categories_are_valid(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    assert indicators["volume_state"] in ("Extreme Surge", "High", "Average", "Low", "N/A")


def test_regime_categories_are_valid(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    assert indicators["regime"] in ("trend_up", "trend_down", "volatile", "sideways", "N/A")


def test_ema_relation_categories_are_valid(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    assert indicators["ema_relation"] in ("bullish_cross", "bearish_cross", "flat", "N/A")


def test_baseline_bullish_cross_low_rsi_returns_buy():
    indicators = {
        "ema_relation": "bullish_cross",
        "rsi": 55.0,
        "regime": "trend_up",
    }
    assert TechnicalAnalyst._compute_baseline(indicators) == "BUY"


def test_baseline_bearish_cross_high_rsi_returns_sell():
    indicators = {
        "ema_relation": "bearish_cross",
        "rsi": 60.0,
        "regime": "trend_down",
    }
    assert TechnicalAnalyst._compute_baseline(indicators) == "SELL"


def test_baseline_na_indicators_returns_hold():
    indicators = {
        "ema_relation": "N/A",
        "rsi": 55.0,
        "regime": "sideways",
    }
    assert TechnicalAnalyst._compute_baseline(indicators) == "HOLD"


def test_bb_pct_between_0_and_1_for_normal_market(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    bb = indicators["bb_pct"]
    if bb != "N/A":
        assert 0.0 <= bb <= 1.0, f"bb_pct={bb} out of normal [0,1] range"


def test_atr_pct_is_positive(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    atr = indicators["atr_pct"]
    if atr != "N/A":
        assert atr > 0, f"atr_pct={atr} should be positive"


def test_volume_ratio_is_positive(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    vr = indicators["volume_ratio"]
    if vr != "N/A":
        assert vr > 0, f"volume_ratio={vr} should be positive"


def test_build_user_prompt_contains_all_sections(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    baseline = TechnicalAnalyst._compute_baseline(indicators)
    prompt = TechnicalAnalyst._build_user_prompt("AAPL", "2024-03-15", indicators, "NEUTRAL", baseline)

    for section in ("PRICE ACTION", "MOMENTUM", "TREND", "VOLATILITY", "VOLUME", "DERIVED", "BASELINE"):
        assert section in prompt, f"Missing section '{section}' in prompt"


def test_no_pandas_objects_in_14_indicator_dict(sample_ohlcv_df):
    indicators = TechnicalAnalyst._compute_indicators(sample_ohlcv_df)
    assert len(indicators) >= 21, f"Expected >=21 keys, got {len(indicators)}"
    for key, val in indicators.items():
        assert not isinstance(val, (pd.Series, pd.DataFrame)), (
            f"Indicator '{key}' is a pandas object — must be a scalar"
        )


# ═══════════════════════════════════════════════════════════════
# NEWS ANALYST — article preparation and prompt
# ═══════════════════════════════════════════════════════════════


def test_prepare_articles_truncates_over_500_words():
    long_summary = " ".join(f"word{i}" for i in range(600))
    articles = [{"headline": "Test", "summary": long_summary, "author": "T", "created_at": "2024-03-15T10:00:00Z"}]

    prepared = NewsAnalyst._prepare_articles(articles)

    word_count = len(prepared[0]["summary"].split())
    assert word_count <= 151, (
        f"Truncated summary has {word_count} words — expected <= 151 (150 + truncation marker)"
    )


def test_prepare_articles_preserves_short_articles():
    short_summary = " ".join(f"word{i}" for i in range(50))
    articles = [{"headline": "Short", "summary": short_summary, "author": "T", "created_at": "2024-03-15T10:00:00Z"}]

    prepared = NewsAnalyst._prepare_articles(articles)
    assert prepared[0]["summary"] == short_summary


def test_build_user_prompt_numbers_articles_correctly():
    articles = [
        {"headline": f"Headline {i}", "summary": f"Summary {i}", "source": "Test", "date": "2024-03-15"}
        for i in range(1, 4)
    ]
    prompt = NewsAnalyst._build_user_prompt("AAPL", "2024-03-15", articles, "NEUTRAL")

    assert "[1]" in prompt
    assert "[2]" in prompt
    assert "[3]" in prompt


def test_empty_news_list_returns_neutral_signal(mock_llm_response):
    agent = NewsAnalyst()
    fake_response = mock_llm_response(json.dumps({
        "signal": 0,
        "confidence": 0.2,
        "summary": "No news available for analysis",
        "key_fact": "No data",
        "reasoning": "Cannot form a directional view without news articles",
    }))

    with patch.object(agent, "_call_llm", return_value=fake_response):
        result = agent.analyze("AAPL", "2024-03-15", news_articles=[])

    assert result.signal == 0
    assert result.confidence <= 0.3


# ═══════════════════════════════════════════════════════════════
# FUNDAMENTALS ANALYST — data fetching and prompt
# ═══════════════════════════════════════════════════════════════


def test_fetch_fundamentals_empty_info_returns_none_values():
    mock_ticker = MagicMock()
    mock_ticker.info = {}

    with patch("agents.fundamentals_analyst.yf.Ticker", return_value=mock_ticker):
        result = FundamentalsAnalyst._fetch_fundamentals("AAPL")

    for key in ("trailing_pe", "free_cashflow", "revenue_growth", "gross_margins", "debt_to_equity"):
        assert result[key] is None, f"Expected None for '{key}', got {result[key]!r}"


def test_fetch_fundamentals_yfinance_exception_returns_none_values():
    with patch("agents.fundamentals_analyst.yf.Ticker", side_effect=Exception("network error")):
        result = FundamentalsAnalyst._fetch_fundamentals("AAPL")

    for key in ("trailing_pe", "free_cashflow", "revenue_growth", "gross_margins", "debt_to_equity"):
        assert result[key] is None, f"Expected None for '{key}', got {result[key]!r}"


def test_build_user_prompt_none_values_formatted_as_na():
    fundamentals = {
        "trailing_pe": None,
        "free_cashflow": None,
        "revenue_growth": None,
        "gross_margins": None,
        "debt_to_equity": None,
        "sector": "Unknown",
        "earnings_within_proximity": False,
    }
    prompt = FundamentalsAnalyst._build_user_prompt("AAPL", "2024-03-15", fundamentals, "NEUTRAL")

    assert "N/A" in prompt
    prompt_without_na_label = prompt.replace("N/A", "")
    assert "None" not in prompt_without_na_label


def test_earnings_flag_true_appears_in_prompt():
    fundamentals = {
        "trailing_pe": 30.0,
        "free_cashflow": 100e9,
        "revenue_growth": 0.15,
        "gross_margins": 0.45,
        "debt_to_equity": 120.0,
        "sector": "Technology",
        "earnings_within_proximity": True,
    }
    prompt = FundamentalsAnalyst._build_user_prompt("AAPL", "2024-03-15", fundamentals, "NEUTRAL")

    assert "earnings_within_proximity: True" in prompt


def test_all_ratios_appear_in_prompt():
    fundamentals = {
        "trailing_pe": 31.7,
        "free_cashflow": 106.31e9,
        "revenue_growth": 0.157,
        "gross_margins": 0.473,
        "debt_to_equity": 102.6,
        "sector": "Technology",
        "earnings_within_proximity": False,
    }
    prompt = FundamentalsAnalyst._build_user_prompt("AAPL", "2024-03-15", fundamentals, "BULL")

    for ratio_name in ("trailing_pe", "free_cashflow", "revenue_growth", "gross_margins", "debt_to_equity"):
        assert ratio_name in prompt, f"Ratio '{ratio_name}' not found in prompt"
