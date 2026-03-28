"""
trader.py — Trader agent.

Receives bull and bear researcher theses, weighs both sides via LLM,
and produces a final TraderDecision (BUY / SELL / HOLD).
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.base import AnalystAgent, TraderDecision
from config.loader import load_prompt

log = logging.getLogger(__name__)

_VALID_DECISIONS = {"BUY", "SELL", "HOLD"}


class Trader(AnalystAgent):
    """Agent that makes the final trading decision from researcher theses."""

    def __init__(self) -> None:
        super().__init__(agent_name="trader")

    def analyze(
        self,
        ticker: str,
        trade_date: str,
        *,
        bull_thesis: dict | None = None,
        bear_thesis: dict | None = None,
        market_regime: str = "NEUTRAL",
        **kwargs: object,
    ) -> TraderDecision:
        """Weigh bull and bear theses and produce a trading decision.

        Args:
            ticker: Stock symbol.
            trade_date: YYYY-MM-DD string.
            bull_thesis: BullResearcher output as a dict.
            bear_thesis: BearResearcher output as a dict.
            market_regime: "BULL", "BEAR", or "NEUTRAL".
        """
        system_prompt, prompt_version = load_prompt("trader")
        model = self._get_model("trader")

        if bull_thesis is None:
            bull_thesis = {}
        if bear_thesis is None:
            bear_thesis = {}

        user_prompt = self._build_user_prompt(
            ticker, trade_date, bull_thesis, bear_thesis, market_regime,
        )

        response = self._call_llm(
            system_prompt,
            user_prompt,
            model,
            prompt_version=prompt_version,
            ticker=ticker,
            trade_date=trade_date,
            role="trader",
        )

        parsed = self._parse_json_and_flag(response.raw_text, response.agent_call_id)
        log.warning("TRADER RAW RESPONSE: %s", response.raw_text[:500])
        log.warning("TRADER PARSED DICT: %s", parsed)

        default_conf = 0.5 if parsed else 0.0
        decision = self._validate_decision(parsed.get("decision", "HOLD"))
        confidence = self._clamp_confidence(parsed.get("confidence", default_conf))

        if confidence < 0.50 and decision != "HOLD":
            log.info(
                "Confidence %.2f below 0.50 — overriding %s to HOLD",
                confidence, decision,
            )
            decision = "HOLD"

        bull_conv = self._safe_conviction(bull_thesis.get("conviction", 0))
        bear_conv = self._safe_conviction(bear_thesis.get("conviction", 0))
        if bull_conv <= 4 and bear_conv <= 4 and decision != "HOLD":
            log.info(
                "Both convictions low (bull=%d, bear=%d) — overriding to HOLD",
                bull_conv, bear_conv,
            )
            decision = "HOLD"

        min_delta = self._cfg.get("risk", {}).get("min_conviction_delta", 2)
        conviction_delta = abs(bull_conv - bear_conv)
        if conviction_delta < min_delta and decision != "HOLD":
            log.info(
                "Conviction delta %d < %d (bull=%d, bear=%d) — overriding %s to HOLD [%s %s]",
                conviction_delta, min_delta, bull_conv, bear_conv, decision,
                ticker, trade_date,
            )
            decision = "HOLD"

        hold_days = int(parsed.get("hold_days", 5))
        if hold_days < 3:
            log.warning(
                "Trader returned hold_days=%d for %s — clamping to 3",
                hold_days, ticker,
            )
            hold_days = 3
        if hold_days > 10:
            hold_days = 10

        return TraderDecision(
            decision=decision,
            confidence=confidence,
            primary_reason=parsed.get("primary_reason", ""),
            hold_days=hold_days,
            reasoning=parsed.get("reasoning", response.raw_text),
            ticker=ticker,
            trade_date=trade_date,
            agent_call_id=response.agent_call_id,
        )

    # -------------------------------------------------------------------
    # Validation / clamping helpers
    # -------------------------------------------------------------------

    @staticmethod
    def _validate_decision(val: str) -> str:
        """Enforce decision is one of BUY, SELL, HOLD."""
        cleaned = str(val).strip().upper()
        if cleaned in _VALID_DECISIONS:
            return cleaned
        log.warning("Invalid decision '%s', defaulting to HOLD", val)
        return "HOLD"

    @staticmethod
    def _safe_conviction(val: object) -> int:
        """Safely convert a conviction value to int, clamped to [0, 10]."""
        try:
            return max(0, min(10, int(float(val))))
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _clamp_hold_days(val: int | float | str) -> int:
        """Clamp hold days to [3, 10]."""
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
        bull_thesis: dict,
        bear_thesis: dict,
        market_regime: str,
    ) -> str:
        """Format the user prompt with both researcher theses."""

        def _format_thesis(label: str, thesis: dict) -> str:
            return (
                f"--- {label} ---\n"
                f"Conviction: {thesis.get('conviction', 'N/A')}/10\n"
                f"Thesis: {thesis.get('thesis', 'No thesis provided')}\n"
                f"Key catalyst: {thesis.get('key_catalyst', 'N/A')}\n"
                f"Rebuttal: {thesis.get('rebuttal', 'N/A')}\n"
                f"Suggested hold days: {thesis.get('suggested_hold_days', 'N/A')}\n"
                f"Reasoning: {thesis.get('reasoning', 'N/A')}"
            )

        bull_block = _format_thesis("BULL RESEARCHER", bull_thesis)
        bear_block = _format_thesis("BEAR RESEARCHER", bear_thesis)

        return (
            f"Ticker: {ticker}\n"
            f"Trade Date: {trade_date}\n"
            f"Market Regime: {market_regime}\n\n"
            f"RESEARCHER THESES:\n\n{bull_block}\n\n{bear_block}"
        )


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    log.info("Trader loaded successfully")

    prompt_text, version = load_prompt("trader")
    log.info("Prompt loaded: %s (%d chars)", version, len(prompt_text))

    assert Trader._validate_decision("BUY") == "BUY"
    assert Trader._validate_decision("sell") == "SELL"
    assert Trader._validate_decision("invalid") == "HOLD"
    assert Trader._validate_decision("  hold  ") == "HOLD"

    assert Trader._clamp_hold_days(1) == 3
    assert Trader._clamp_hold_days(15) == 10
    assert Trader._clamp_hold_days(7) == 7

    test_bull = {
        "conviction": 8, "thesis": "Strong momentum and catalysts.",
        "key_catalyst": "Revenue acceleration", "rebuttal": "Valuation is fair given growth",
        "suggested_hold_days": 7, "reasoning": "All indicators align bullish.",
    }
    test_bear = {
        "conviction": 4, "thesis": "Growth may be slowing.",
        "key_catalyst": "Revenue deceleration", "rebuttal": "Technical picture still strong",
        "suggested_hold_days": 5, "reasoning": "Only fundamentals weakening.",
    }

    user_prompt = Trader._build_user_prompt("AAPL", "2024-03-15", test_bull, test_bear, "BULL")
    assert "Ticker: AAPL" in user_prompt
    assert "BULL RESEARCHER" in user_prompt
    assert "BEAR RESEARCHER" in user_prompt
    assert "Revenue acceleration" in user_prompt
    assert "Market Regime: BULL" in user_prompt

    log.info("trader.py self-test passed")
