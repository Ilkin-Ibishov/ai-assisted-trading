"""
news_analyst.py — News sentiment analyst agent.

Reads recent news articles for a ticker and produces an AnalystOutput
with a bullish/neutral/bearish signal derived from the sentiment scale
defined in context/agents.md.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.base import AnalystAgent, AnalystOutput
from config.loader import load_config, load_prompt
from pipeline.pipeline import fetch_news_for_day

log = logging.getLogger(__name__)


class NewsAnalyst(AnalystAgent):
    """Analyst agent that derives a trading signal from news sentiment."""

    def __init__(self) -> None:
        super().__init__(agent_name="news_analyst")

    def analyze(
        self,
        ticker: str,
        trade_date: str,
        *,
        news_articles: list[dict] | None = None,
        market_regime: str = "NEUTRAL",
        **kwargs: object,
    ) -> AnalystOutput:
        """Analyse news for *ticker* on *trade_date* and return an AnalystOutput.

        Args:
            ticker: Stock symbol.
            trade_date: YYYY-MM-DD string.
            news_articles: Pre-fetched articles. Fetched automatically if None.
            market_regime: "BULL", "BEAR", or "NEUTRAL".
        """
        system_prompt, prompt_version = load_prompt("news_analyst")
        model = self._get_model("analyst")

        if news_articles is None:
            news_articles = fetch_news_for_day(ticker, trade_date)

        prepared = self._prepare_articles(news_articles)
        user_prompt = self._build_user_prompt(ticker, trade_date, prepared, market_regime)

        response = self._call_llm(
            system_prompt,
            user_prompt,
            model,
            prompt_version=prompt_version,
            ticker=ticker,
            trade_date=trade_date,
            role="analyst",
        )

        parsed = self._parse_json_and_flag(response.raw_text, response.agent_call_id)

        return AnalystOutput(
            signal=self._clamp_signal(parsed.get("signal", 0)),
            confidence=self._clamp_confidence(parsed.get("confidence", 0.5)),
            summary=parsed.get("summary", ""),
            key_fact=parsed.get("key_fact", ""),
            reasoning=parsed.get("reasoning", response.raw_text),
            agent="news",
            ticker=ticker,
            trade_date=trade_date,
            agent_call_id=response.agent_call_id,
        )

    # -------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------

    @staticmethod
    def _prepare_articles(articles: list[dict]) -> list[dict]:
        """Truncate articles exceeding 500 words to 150 words."""
        cfg = load_config()
        max_words = cfg["data"]["max_article_words"]
        target_words = 150

        prepared: list[dict] = []
        for article in articles:
            summary = article.get("summary", article.get("headline", ""))
            words = summary.split()
            if len(words) > max_words:
                summary = " ".join(words[:target_words]) + " [truncated]"
            prepared.append({
                "headline": article.get("headline", ""),
                "summary": summary,
                "source": article.get("author", ""),
                "date": article.get("created_at", ""),
            })
        return prepared

    @staticmethod
    def _build_user_prompt(
        ticker: str,
        trade_date: str,
        articles: list[dict],
        market_regime: str,
    ) -> str:
        """Format the user prompt with ticker context and news articles."""
        if not articles:
            news_block = "No news articles available for this date."
        else:
            lines: list[str] = []
            for i, a in enumerate(articles, 1):
                lines.append(
                    f"[{i}] {a['headline']}\n"
                    f"    Source: {a['source']} | Date: {a['date']}\n"
                    f"    {a['summary']}"
                )
            news_block = "\n\n".join(lines)

        return (
            f"Ticker: {ticker}\n"
            f"Trade Date: {trade_date}\n"
            f"Market Regime: {market_regime}\n\n"
            f"NEWS ARTICLES:\n\n{news_block}"
        )


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    log.info("NewsAnalyst loaded successfully")

    prompt_text, version = load_prompt("news_analyst")
    log.info("Prompt loaded: %s (%d chars)", version, len(prompt_text))

    test_articles = [
        {"headline": "AAPL beats earnings by 12%", "summary": "Apple reported strong Q4.",
         "author": "Reuters", "created_at": "2024-01-25T08:00:00"},
        {"headline": "New iPhone launch date announced", "summary": "Apple to launch iPhone 16.",
         "author": "Bloomberg", "created_at": "2024-01-25T07:30:00"},
    ]
    prepared = NewsAnalyst._prepare_articles(test_articles)
    assert len(prepared) == 2, "Article preparation failed"
    assert prepared[0]["headline"] == "AAPL beats earnings by 12%"

    user_prompt = NewsAnalyst._build_user_prompt("AAPL", "2024-01-25", prepared, "BULL")
    assert "Ticker: AAPL" in user_prompt
    assert "Market Regime: BULL" in user_prompt
    assert "AAPL beats earnings" in user_prompt

    log.info("news_analyst.py self-test passed")
