"""
fundamentals_analyst.py — Fundamentals analysis agent.

Fetches key financial ratios via yfinance, checks earnings proximity,
and passes scalar values to the LLM for evaluation. Never sends the
raw Ticker.info dict to the prompt.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import yfinance as yf

from agents.base import AnalystAgent, AnalystOutput
from config.loader import load_config, load_prompt

log = logging.getLogger(__name__)

_RATIO_FIELDS: list[tuple[str, str]] = [
    ("trailingPE",    "trailing_pe"),
    ("freeCashflow",  "free_cashflow"),
    ("revenueGrowth", "revenue_growth"),
    ("grossMargins",  "gross_margins"),
    ("debtToEquity",  "debt_to_equity"),
]


class FundamentalsAnalyst(AnalystAgent):
    """Analyst agent that derives a trading signal from fundamental ratios."""

    def __init__(self) -> None:
        super().__init__(agent_name="fundamentals_analyst")

    def analyze(
        self,
        ticker: str,
        trade_date: str,
        *,
        fundamentals: dict | None = None,
        market_regime: str = "NEUTRAL",
        **kwargs: object,
    ) -> AnalystOutput:
        """Evaluate fundamentals for *ticker* on *trade_date*.

        Args:
            ticker: Stock symbol.
            trade_date: YYYY-MM-DD string.
            fundamentals: Pre-fetched ratios dict. Fetched from yfinance if None.
            market_regime: "BULL", "BEAR", or "NEUTRAL".
        """
        system_prompt, prompt_version = load_prompt("fundamentals_analyst")
        model = self._get_model("analyst")

        if fundamentals is None:
            fundamentals = self._fetch_fundamentals(ticker)

        core_values = [fundamentals.get(local) for _, local in _RATIO_FIELDS]
        if all(v is None for v in core_values):
            log.warning("No fundamental data for %s — returning neutral signal", ticker)
            return AnalystOutput(
                signal=0, confidence=0.0,
                summary="No fundamental data available.",
                key_fact="Missing fundamental ratios",
                reasoning="Cannot evaluate fundamentals without financial data from yfinance.",
                agent="fundamentals", ticker=ticker, trade_date=trade_date,
                agent_call_id=None,
            )

        proximity_days = self._cfg["risk"]["earnings_proximity_days"]
        earnings_near = self._check_earnings_proximity(ticker, trade_date, proximity_days)
        fundamentals["earnings_within_proximity"] = earnings_near

        user_prompt = self._build_user_prompt(ticker, trade_date, fundamentals, market_regime)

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
            agent="fundamentals",
            ticker=ticker,
            trade_date=trade_date,
            agent_call_id=response.agent_call_id,
        )

    # -------------------------------------------------------------------
    # Data fetching (Python only — no LLM)
    # -------------------------------------------------------------------

    @staticmethod
    def _fetch_fundamentals(ticker: str) -> dict:
        """Fetch key fundamental ratios from yfinance Ticker.info.

        Returns a dict of scalar values ready for prompt formatting.
        Missing fields are set to None.
        """
        try:
            info = yf.Ticker(ticker).info
        except Exception as exc:
            log.warning("yfinance fetch failed for %s: %s", ticker, exc)
            info = {}

        result: dict = {}
        for yf_key, local_key in _RATIO_FIELDS:
            result[local_key] = info.get(yf_key)
        result["sector"] = info.get("sector", "Unknown")
        return result

    @staticmethod
    def _check_earnings_proximity(
        ticker: str, trade_date_str: str, proximity_days: int,
    ) -> bool:
        """Return True if an earnings date falls within *proximity_days* of *trade_date*."""
        trade_dt = datetime.strptime(trade_date_str, "%Y-%m-%d")
        try:
            ed = yf.Ticker(ticker).get_earnings_dates(limit=12)
            if ed is None or ed.empty:
                return False
            for ts in ed.index:
                naive = ts.to_pydatetime().replace(tzinfo=None)
                if abs((naive - trade_dt).days) <= proximity_days:
                    return True
        except Exception as exc:
            log.debug("Could not fetch earnings dates for %s: %s", ticker, exc)
        return False

    # -------------------------------------------------------------------
    # Prompt formatting
    # -------------------------------------------------------------------

    @staticmethod
    def _format_value(key: str, val: object) -> str:
        """Format a fundamental value for human-readable display in the prompt."""
        if val is None:
            return "N/A"
        if key == "free_cashflow" and isinstance(val, (int, float)):
            if abs(val) >= 1e9:
                return f"${val / 1e9:.2f}B"
            if abs(val) >= 1e6:
                return f"${val / 1e6:.1f}M"
            return f"${val:,.0f}"
        if key in ("revenue_growth", "gross_margins") and isinstance(val, (int, float)):
            return f"{val * 100:.1f}%"
        if key in ("trailing_pe", "debt_to_equity") and isinstance(val, (int, float)):
            return f"{val:.1f}"
        return str(val)

    @staticmethod
    def _build_user_prompt(
        ticker: str,
        trade_date: str,
        fundamentals: dict,
        market_regime: str,
    ) -> str:
        """Format the user prompt with ticker context and fundamental ratios."""
        display_order = [
            "trailing_pe", "free_cashflow", "revenue_growth",
            "gross_margins", "debt_to_equity", "sector",
            "earnings_within_proximity",
        ]
        ratio_lines: list[str] = []
        for key in display_order:
            val = fundamentals.get(key)
            if key == "earnings_within_proximity":
                ratio_lines.append(f"  {key}: {val}")
            else:
                ratio_lines.append(
                    f"  {key}: {FundamentalsAnalyst._format_value(key, val)}"
                )

        return (
            f"Ticker: {ticker}\n"
            f"Trade Date: {trade_date}\n"
            f"Market Regime: {market_regime}\n\n"
            f"FUNDAMENTAL RATIOS:\n" + "\n".join(ratio_lines)
        )


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    log.info("FundamentalsAnalyst loaded successfully")

    prompt_text, version = load_prompt("fundamentals_analyst")
    log.info("Prompt loaded: %s (%d chars)", version, len(prompt_text))

    fundamentals = FundamentalsAnalyst._fetch_fundamentals("AAPL")
    assert isinstance(fundamentals, dict), "_fetch_fundamentals must return dict"
    assert "trailing_pe" in fundamentals, "Missing trailing_pe"
    assert "free_cashflow" in fundamentals, "Missing free_cashflow"
    assert "revenue_growth" in fundamentals, "Missing revenue_growth"
    assert "gross_margins" in fundamentals, "Missing gross_margins"
    assert "debt_to_equity" in fundamentals, "Missing debt_to_equity"

    for key in ("trailing_pe", "free_cashflow", "revenue_growth", "gross_margins", "debt_to_equity"):
        val = fundamentals[key]
        assert val is None or isinstance(val, (int, float)), (
            f"Ratio '{key}' must be a scalar or None, got {type(val)}"
        )

    fv = FundamentalsAnalyst._format_value
    log.info(
        "Fundamentals fetched for AAPL: PE=%s, FCF=%s, RevGrowth=%s, Margins=%s, D/E=%s",
        fv("trailing_pe", fundamentals["trailing_pe"]),
        fv("free_cashflow", fundamentals["free_cashflow"]),
        fv("revenue_growth", fundamentals["revenue_growth"]),
        fv("gross_margins", fundamentals["gross_margins"]),
        fv("debt_to_equity", fundamentals["debt_to_equity"]),
    )

    user_prompt = FundamentalsAnalyst._build_user_prompt(
        "AAPL", "2024-01-25",
        {**fundamentals, "earnings_within_proximity": False},
        "BULL",
    )
    assert "Ticker: AAPL" in user_prompt
    assert "FUNDAMENTAL RATIOS" in user_prompt
    assert "trailing_pe" in user_prompt
    assert isinstance(user_prompt, str)

    log.info("fundamentals_analyst.py self-test passed")
