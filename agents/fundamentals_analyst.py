"""
fundamentals_analyst.py — Fundamentals analysis agent.

Fetches key financial ratios via yfinance, checks earnings proximity,
and passes scalar values to the LLM for evaluation. Never sends the
raw Ticker.info dict to the prompt.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
from datetime import datetime
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import pandas as pd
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
        ohlcv_df: pd.DataFrame | None = None,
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

        price_context = self._compute_price_context(ticker, trade_date, ohlcv_df)
        user_prompt = self._build_user_prompt(
            ticker, trade_date, fundamentals, market_regime, price_context,
        )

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

        Uses a per-ticker JSON file cache at data/fundamentals/{ticker}.json.
        Returns a dict of scalar values ready for prompt formatting.
        Missing fields are set to None.
        """
        cache_dir = Path(os.environ.get("DATA_DIR", "data")) / "fundamentals"
        cache_path = cache_dir / f"{ticker}.json"

        if cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                log.info("Loaded cached fundamentals for %s", ticker)
                return cached
            except (json.JSONDecodeError, OSError) as exc:
                log.warning("Corrupt fundamentals cache for %s: %s", ticker, exc)

        try:
            info = yf.Ticker(ticker).info
        except Exception as exc:
            log.warning("yfinance fetch failed for %s: %s", ticker, exc)
            info = {}

        result: dict = {}
        for yf_key, local_key in _RATIO_FIELDS:
            result[local_key] = info.get(yf_key)
        result["sector"] = info.get("sector", "Unknown")

        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        except OSError as exc:
            log.error("Failed to cache fundamentals for %s: %s", ticker, exc)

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
    # Price context (day-varying OHLCV-based metrics)
    # -------------------------------------------------------------------

    @staticmethod
    def _compute_price_context(
        ticker: str,
        trade_date: str,
        ohlcv_df: pd.DataFrame | None,
    ) -> dict:
        """Compute day-varying price metrics for fundamentals context.

        All data is strictly before trade_date (no lookahead).
        Returns a dict with scalar values; None for unavailable metrics.
        """
        if ohlcv_df is None or ohlcv_df.empty:
            return {}

        from pipeline.pipeline import _filter_ohlcv_before
        df = _filter_ohlcv_before(ohlcv_df, trade_date)
        if len(df) < 5:
            return {}

        close = df["close"]
        current = float(close.iloc[-1])

        ctx: dict = {}

        # 5-day and 20-day price change %
        ctx["price_change_5d"] = round(
            (current - float(close.iloc[-5])) / float(close.iloc[-5]) * 100, 2,
        )
        if len(df) >= 20:
            ctx["price_change_20d"] = round(
                (current - float(close.iloc[-20])) / float(close.iloc[-20]) * 100, 2,
            )

        # 52-week (252 trading days) high/low distance
        lookback = min(len(df), 252)
        recent = close.iloc[-lookback:]
        high_52w = float(recent.max())
        low_52w = float(recent.min())
        if high_52w > 0:
            ctx["dist_from_52w_high"] = round(
                (current - high_52w) / high_52w * 100, 2,
            )
        if low_52w > 0:
            ctx["dist_from_52w_low"] = round(
                (current - low_52w) / low_52w * 100, 2,
            )

        # ATR14 as % of price
        if len(df) >= 14:
            high = df["high"].iloc[-14:]
            low = df["low"].iloc[-14:]
            prev_close = close.iloc[-15:-1] if len(df) >= 15 else close.iloc[-14:]
            tr_vals = []
            for i in range(len(high)):
                h = float(high.iloc[i])
                lo = float(low.iloc[i])
                pc = float(prev_close.iloc[i]) if i < len(prev_close) else float(close.iloc[-14 + i])
                tr_vals.append(max(h - lo, abs(h - pc), abs(lo - pc)))
            atr14 = sum(tr_vals) / len(tr_vals)
            if current > 0 and not math.isnan(atr14):
                ctx["atr_pct"] = round(atr14 / current * 100, 2)

        return ctx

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
        price_context: dict | None = None,
    ) -> str:
        """Format the user prompt with ticker context, fundamental ratios, and price context."""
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

        prompt = (
            f"Ticker: {ticker}\n"
            f"Trade Date: {trade_date}\n"
            f"Market Regime: {market_regime}\n\n"
            f"FUNDAMENTAL RATIOS:\n" + "\n".join(ratio_lines)
        )

        if price_context:
            ctx_lines: list[str] = []
            label_map = {
                "price_change_5d": "5-day price change",
                "price_change_20d": "20-day price change",
                "dist_from_52w_high": "Distance from 52-week high",
                "dist_from_52w_low": "Distance from 52-week low",
                "atr_pct": "Daily volatility (ATR14/price)",
            }
            for key, label in label_map.items():
                val = price_context.get(key)
                if val is not None:
                    ctx_lines.append(f"  {label}: {val:+.2f}%")
            if ctx_lines:
                prompt += f"\n\nPRICE CONTEXT (as of {trade_date}):\n" + "\n".join(ctx_lines)

        return prompt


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
