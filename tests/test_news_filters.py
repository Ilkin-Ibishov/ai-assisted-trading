"""
test_news_filters.py — Unit tests for news article quality filters.

Tests the three filter functions and the combined filter pipeline added
to pipeline/pipeline.py to address the audit finding that ~70-80% of
Finnhub articles tagged to a ticker are irrelevant.
"""

from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from pipeline.pipeline import (
    _apply_news_filters,
    _deduplicate_articles,
    _filter_articles_by_relevance,
    _filter_empty_summaries,
)


# ---------------------------------------------------------------------------
# Relevance filter
# ---------------------------------------------------------------------------


def test_relevance_filter_keeps_relevant_headline():
    """Article with ticker in headline is kept."""
    articles = [{"headline": "Apple Reports Record Revenue", "summary": "Apple Inc reported strong Q4 results exceeding analyst expectations across all segments."}]
    result = _filter_articles_by_relevance(articles, "AAPL")
    assert len(result) == 1


def test_relevance_filter_removes_irrelevant_article():
    """Article about a different company is removed."""
    articles = [{"headline": "Nvidia Tops Chip Market with $150B Revenue", "summary": "Nvidia Corporation reported record semiconductor revenue for the fiscal year."}]
    result = _filter_articles_by_relevance(articles, "AAPL")
    assert len(result) == 0


def test_relevance_filter_matches_company_name():
    """'JPMorgan' in headline matches JPM ticker."""
    articles = [{"headline": "JPMorgan Earnings Beat Expectations", "summary": "JPMorgan Chase reported quarterly earnings that exceeded analyst forecasts significantly."}]
    result = _filter_articles_by_relevance(articles, "JPM")
    assert len(result) == 1


def test_relevance_filter_matches_jp_morgan_variant():
    """'J.P. Morgan' variant also matches JPM ticker."""
    articles = [{"headline": "J.P. Morgan Raises Dividend After Strong Quarter", "summary": "The bank announced a dividend increase following strong quarterly performance across divisions."}]
    result = _filter_articles_by_relevance(articles, "JPM")
    assert len(result) == 1


def test_relevance_filter_checks_summary_fallback():
    """If headline doesn't match, checks first 200 chars of summary."""
    articles = [{"headline": "Big Bank Results Surprise Wall Street", "summary": "JPMorgan Chase reported better-than-expected quarterly earnings driven by strong trading revenue and investment banking fees."}]
    result = _filter_articles_by_relevance(articles, "JPM")
    assert len(result) == 1


def test_relevance_filter_returns_empty_gracefully():
    """All articles filtered out returns empty list, no crash."""
    articles = [{"headline": "Random Corp News About Nothing", "summary": "This article is not about any company in our universe at all."}]
    result = _filter_articles_by_relevance(articles, "AAPL")
    assert result == []


def test_relevance_filter_empty_input():
    """Empty input returns empty output."""
    assert _filter_articles_by_relevance([], "AAPL") == []


def test_relevance_filter_short_ticker_uses_company_name():
    """Short tickers (V, MA, HD) match on company name, not ticker symbol."""
    # "V" should not match just because the letter V appears
    articles = [{"headline": "Very Large Deal Announced", "summary": "A very large corporate acquisition was announced today involving multiple parties."}]
    result = _filter_articles_by_relevance(articles, "V")
    assert len(result) == 0

    # "Visa" should match
    articles_visa = [{"headline": "Visa Reports Strong Payment Volume Growth", "summary": "Visa Inc saw payment volumes increase significantly driven by cross-border transactions."}]
    result_visa = _filter_articles_by_relevance(articles_visa, "V")
    assert len(result_visa) == 1


def test_relevance_filter_short_ticker_ma():
    """MA (Mastercard) matches on company name, not 'MA' substring."""
    articles = [{"headline": "MAGA Rally Drives Market Higher Today", "summary": "Market sentiment improved sharply today driven by political developments and investor optimism about policy."}]
    result = _filter_articles_by_relevance(articles, "MA")
    assert len(result) == 0

    articles_mc = [{"headline": "Mastercard Revenue Beats Estimates By Wide Margin", "summary": "Mastercard reported quarterly revenue that significantly exceeded Wall Street consensus estimates this quarter."}]
    result_mc = _filter_articles_by_relevance(articles_mc, "MA")
    assert len(result_mc) == 1


# ---------------------------------------------------------------------------
# Empty summary filter
# ---------------------------------------------------------------------------


def test_empty_filter_removes_whitespace_only():
    """Article with whitespace-only summary is removed."""
    articles = [{"headline": "Test Headline Here", "summary": "   \n\n\n  "}]
    result = _filter_empty_summaries(articles, min_words=10)
    assert len(result) == 0


def test_empty_filter_removes_url_only():
    """Article with URL-only summary is removed."""
    articles = [{"headline": "Test Headline Here", "summary": "https://news.example.com/article/12345"}]
    result = _filter_empty_summaries(articles, min_words=10)
    assert len(result) == 0


def test_empty_filter_removes_short_fragment():
    """Article with very short summary fragment is removed."""
    articles = [{"headline": "Test Headline Here", "summary": "\n\n\n\nSwing In Sentiment\n\n\n"}]
    result = _filter_empty_summaries(articles, min_words=10)
    assert len(result) == 0


def test_empty_filter_keeps_substantive_summary():
    """Article with substantive summary is kept."""
    articles = [{"headline": "Test", "summary": "Apple reported quarterly earnings that exceeded analyst expectations by a wide margin across all product categories."}]
    result = _filter_empty_summaries(articles, min_words=10)
    assert len(result) == 1


def test_empty_filter_empty_input():
    """Empty input returns empty output."""
    assert _filter_empty_summaries([], min_words=10) == []


def test_empty_filter_none_summary():
    """Article with None summary is removed."""
    articles = [{"headline": "Test Headline", "summary": None}]
    result = _filter_empty_summaries(articles, min_words=10)
    assert len(result) == 0


def test_empty_filter_min_words_zero_keeps_all():
    """When min_words=0, even empty summaries pass (filter disabled)."""
    articles = [{"headline": "Test", "summary": ""}]
    result = _filter_empty_summaries(articles, min_words=0)
    assert len(result) == 1


# ---------------------------------------------------------------------------
# Deduplication filter
# ---------------------------------------------------------------------------


def test_dedup_removes_near_identical_headlines():
    """Near-duplicate headlines are deduplicated, keeping the longer summary."""
    articles = [
        {"headline": "Nvidia Revenue Hits Record $150 Billion in 2025", "summary": "Full article with detailed analysis of revenue breakdown by segment and region."},
        {"headline": "Nvidia Revenue Hits Record $150B in 2025", "summary": "Short summary only."},
    ]
    result = _deduplicate_articles(articles, threshold=0.6)
    assert len(result) == 1
    assert "Full article" in result[0]["summary"]


def test_dedup_keeps_different_stories():
    """Clearly different headlines are both kept."""
    articles = [
        {"headline": "Apple Reports Quarterly Earnings Beat", "summary": "Apple reported strong results."},
        {"headline": "Microsoft Azure Growth Slows Down", "summary": "Cloud growth decelerated this quarter."},
    ]
    result = _deduplicate_articles(articles, threshold=0.6)
    assert len(result) == 2


def test_dedup_handles_single_article():
    """Single article passes through unchanged."""
    articles = [{"headline": "Test Article Headline", "summary": "Test summary content here."}]
    result = _deduplicate_articles(articles, threshold=0.6)
    assert len(result) == 1


def test_dedup_handles_empty_input():
    """Empty input returns empty output."""
    assert _deduplicate_articles([], threshold=0.6) == []


def test_dedup_empty_headline_no_crash():
    """Articles with empty headlines don't cause division by zero."""
    articles = [
        {"headline": "", "summary": "Summary one with enough words."},
        {"headline": "", "summary": "Summary two with enough words."},
    ]
    result = _deduplicate_articles(articles, threshold=0.6)
    assert len(result) == 2  # empty word sets → no intersection → both kept


# ---------------------------------------------------------------------------
# Combined filter pipeline (_apply_news_filters)
# ---------------------------------------------------------------------------


def test_apply_filters_full_pipeline_on_noisy_data():
    """Simulate the real Finnhub problem: 10 articles, most irrelevant."""
    articles = [
        {"headline": "Apple Cuts China App Store Fees to 25 Percent", "summary": "Apple Inc announced a reduction in developer fees for Chinese App Store to twenty-five percent effective March."},
        {"headline": "Steve Jobs Worried His Porsche Would Signal Wealth", "summary": "A historical anecdote about the late Apple founder and his relationship with luxury cars and public image."},
        {"headline": "Nvidia Tops Chip Market with Record Revenue", "summary": "Nvidia Corporation reported record semiconductor revenue driven by artificial intelligence demand globally."},
        {"headline": "Great Magnificent 7 Breakup Is Here", "summary": "Sector ETF commentary about tech stocks diverging in performance during the current market cycle."},
        {"headline": "Apple Watch Patent Victory in Federal Court", "summary": "Apple won a significant patent dispute regarding its smartwatch design in a recent federal court ruling this week."},
        {"headline": "", "summary": "   "},
        {"headline": "S&P 500 Down But Tech ETFs Up", "summary": "https://example.com/article"},
        {"headline": "Apple Cuts China Fees to 25 Percent Starting March", "summary": "Apple reducing developer fees in China to attract more applications to their platform ecosystem."},
        {"headline": "Olaplex Hair Care Quarterly Results Released", "summary": "Olaplex reported their quarterly earnings results showing continued decline in revenue and margin."},
        {"headline": "Buy American Express Stock for Long Term", "summary": "Warren Buffett portfolio analysis showing potential upside in American Express stock position."},
    ]

    cfg = {
        "data": {
            "news_filters": {
                "relevance_enabled": True,
                "empty_summary_min_words": 10,
                "dedup_enabled": True,
                "dedup_threshold": 0.6,
            },
        },
    }

    result = _apply_news_filters(articles, "AAPL", cfg)

    # Should keep: Apple Cuts China (original), Steve Jobs (has "Apple"), Apple Watch Patent
    # Should remove: Nvidia, Magnificent 7, empty, URL-only, near-dup Apple Cuts, Olaplex, AmEx
    assert len(result) <= 4
    assert len(result) >= 2  # at least Apple Cuts + Apple Watch
    headlines = [a["headline"] for a in result]
    assert any("Apple Cuts" in h for h in headlines)
    assert any("Apple Watch" in h for h in headlines)
    # Nvidia article should be gone
    assert not any("Nvidia" in h for h in headlines)
    # Olaplex should be gone
    assert not any("Olaplex" in h for h in headlines)


def test_apply_filters_disabled_returns_all():
    """When all filters are disabled, all articles pass through."""
    articles = [
        {"headline": "Random Article About Nothing", "summary": ""},
        {"headline": "Another Random Article Here", "summary": "x"},
    ]
    cfg = {
        "data": {
            "news_filters": {
                "relevance_enabled": False,
                "empty_summary_min_words": 0,
                "dedup_enabled": False,
                "dedup_threshold": 0.6,
            },
        },
    }
    result = _apply_news_filters(articles, "AAPL", cfg)
    assert len(result) == 2


def test_apply_filters_missing_config_defaults_to_enabled():
    """When news_filters key is missing from config, filters default to enabled."""
    articles = [
        {"headline": "Nvidia GPU Sales Surge", "summary": "Nvidia reported strong graphics processing unit sales growth this quarter across all segments."},
    ]
    cfg = {"data": {}}  # no news_filters key
    result = _apply_news_filters(articles, "AAPL", cfg)
    # Nvidia article should be filtered out for AAPL
    assert len(result) == 0
