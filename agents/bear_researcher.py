"""
bear_researcher.py — Bear-case researcher agent.

Synthesizes analyst reports (news, technical, fundamentals) into a
compelling bear thesis with conviction score and hold-days recommendation.
Uses the existing prompts/bear_researcher_v1.txt prompt via load_prompt().
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.base import AnalystAgent, ResearcherOutput
from config.loader import load_prompt

log = logging.getLogger(__name__)


class BearResearcher(AnalystAgent):
    """Researcher agent that constructs a bear-case thesis from analyst reports."""

    def __init__(self) -> None:
        super().__init__(agent_name="bear_researcher")

    def analyze(
        self,
        ticker: str,
        trade_date: str,
        *,
        analyst_outputs: dict[str, dict] | None = None,
        market_regime: str = "NEUTRAL",
        **kwargs: object,
    ) -> ResearcherOutput:
        """Build a bear thesis from analyst reports.

        Args:
            ticker: Stock symbol.
            trade_date: YYYY-MM-DD string.
            analyst_outputs: Dict keyed by agent name ("news", "technical",
                "fundamentals"), each value is an AnalystOutput as a dict.
            market_regime: "BULL", "BEAR", or "NEUTRAL".
        """
        system_prompt, prompt_version = load_prompt("bear_researcher")
        model = self._get_model("researcher")

        if analyst_outputs is None:
            analyst_outputs = {}

        user_prompt = self._build_user_prompt(
            ticker, trade_date, analyst_outputs, market_regime,
        )

        response = self._call_llm(
            system_prompt,
            user_prompt,
            model,
            prompt_version=prompt_version,
            ticker=ticker,
            trade_date=trade_date,
            role="researcher",
        )

        parsed = self._parse_json_and_flag(response.raw_text, response.agent_call_id)

        return ResearcherOutput(
            side="bear",
            reasoning=parsed.get("reasoning", response.raw_text),
            thesis=parsed.get("thesis", ""),
            conviction=self._clamp_conviction(parsed.get("conviction", 5)),
            key_catalyst=parsed.get("key_catalyst", ""),
            rebuttal=parsed.get("bull_rebuttal", ""),
            suggested_hold_days=self._clamp_hold_days(
                parsed.get("suggested_hold_days", 5),
            ),
            ticker=ticker,
            trade_date=trade_date,
            agent_call_id=response.agent_call_id,
        )

    # -------------------------------------------------------------------
    # Clamping helpers
    # -------------------------------------------------------------------

    @staticmethod
    def _clamp_conviction(val: int | float | str) -> int:
        """Clamp conviction to [1, 10]."""
        try:
            return max(1, min(10, int(float(val))))
        except (ValueError, TypeError):
            log.warning("Invalid conviction value '%s', defaulting to 5", val)
            return 5

    @staticmethod
    def _clamp_hold_days(val: int | float | str) -> int:
        """Clamp suggested hold days to [3, 10]."""
        try:
            return max(3, min(10, int(float(val))))
        except (ValueError, TypeError):
            log.warning("Invalid hold_days value '%s', defaulting to 5", val)
            return 5

    # -------------------------------------------------------------------
    # Prompt formatting
    # -------------------------------------------------------------------

    @staticmethod
    def _build_user_prompt(
        ticker: str,
        trade_date: str,
        analyst_outputs: dict[str, dict],
        market_regime: str,
    ) -> str:
        """Format the user prompt with analyst reports as structured context."""
        sections: list[str] = []
        for agent_name in ("news", "technical", "fundamentals"):
            report = analyst_outputs.get(agent_name, {})
            signal = report.get("signal", "N/A")
            confidence = report.get("confidence", "N/A")
            summary = report.get("summary", "No report available")
            key_fact = report.get("key_fact", "N/A")
            sections.append(
                f"--- {agent_name.upper()} ANALYST ---\n"
                f"Signal: {signal} | Confidence: {confidence}\n"
                f"Summary: {summary}\n"
                f"Key fact: {key_fact}"
            )

        reports_block = "\n\n".join(sections)

        return (
            f"Ticker: {ticker}\n"
            f"Trade Date: {trade_date}\n"
            f"Market Regime: {market_regime}\n\n"
            f"ANALYST REPORTS:\n\n{reports_block}"
        )


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    log.info("BearResearcher loaded successfully")

    prompt_text, version = load_prompt("bear_researcher")
    log.info("Prompt loaded: %s (%d chars)", version, len(prompt_text))

    test_outputs = {
        "news": {
            "signal": -1, "confidence": 0.7,
            "summary": "Regulatory investigation announced.", "key_fact": "SEC probe",
        },
        "technical": {
            "signal": -1, "confidence": 0.65,
            "summary": "Bearish momentum.", "key_fact": "RSI=74, death cross",
        },
        "fundamentals": {
            "signal": 0, "confidence": 0.5,
            "summary": "Mixed fundamentals.", "key_fact": "PE=35, FCF declining",
        },
    }

    user_prompt = BearResearcher._build_user_prompt(
        "AAPL", "2024-01-25", test_outputs, "NEUTRAL",
    )
    assert "Ticker: AAPL" in user_prompt
    assert "ANALYST REPORTS" in user_prompt
    assert "NEWS ANALYST" in user_prompt
    assert "TECHNICAL ANALYST" in user_prompt
    assert "FUNDAMENTALS ANALYST" in user_prompt
    assert "SEC probe" in user_prompt
    assert isinstance(user_prompt, str)

    assert BearResearcher._clamp_conviction(12) == 10
    assert BearResearcher._clamp_conviction(0) == 1
    assert BearResearcher._clamp_conviction(7) == 7
    assert BearResearcher._clamp_hold_days(15) == 10
    assert BearResearcher._clamp_hold_days(1) == 3
    assert BearResearcher._clamp_hold_days(5) == 5

    log.info("bear_researcher.py self-test passed")
