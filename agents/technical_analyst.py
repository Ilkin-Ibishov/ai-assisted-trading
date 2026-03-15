"""
technical_analyst.py — Technical analysis agent.

Computes 14 indicators using TA-Lib plus derived categorical features,
then passes scalar indicator values and a deterministic baseline signal
to the LLM for interpretation. Never sends raw OHLCV rows to the prompt.
"""

from __future__ import annotations

import logging
import math
import sys
from pathlib import Path

import pandas as pd

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.base import AnalystAgent, AnalystOutput
from config.loader import load_config, load_prompt
from pipeline.pipeline import load_ohlcv, _filter_ohlcv_before

log = logging.getLogger(__name__)

_ALL_INDICATOR_KEYS = [
    "rsi", "rsi_slope", "ema9", "ema21", "ema_relation", "ema_distance_pct",
    "sma50", "sma200", "golden_cross", "atr_pct", "bb_pct",
    "volume_ratio", "volume_state", "regime",
    "close", "prev_close", "price_change_1d", "price_change_5d",
    "high_20d", "low_20d", "data_points",
]


class TechnicalAnalyst(AnalystAgent):
    """Analyst agent that derives a trading signal from technical indicators."""

    def __init__(self) -> None:
        super().__init__(agent_name="technical_analyst")

    def analyze(
        self,
        ticker: str,
        trade_date: str,
        *,
        ohlcv_df: pd.DataFrame | None = None,
        market_regime: str = "NEUTRAL",
        **kwargs: object,
    ) -> AnalystOutput:
        """Compute indicators and call LLM for technical analysis.

        Args:
            ticker: Stock symbol.
            trade_date: YYYY-MM-DD string.
            ohlcv_df: Pre-loaded DataFrame. Loaded from cache if None.
            market_regime: "BULL", "BEAR", or "NEUTRAL".
        """
        system_prompt, prompt_version = load_prompt("technical_analyst")
        model = self._get_model("analyst")

        if ohlcv_df is None:
            ohlcv_df = load_ohlcv(ticker)

        if ohlcv_df is None or ohlcv_df.empty:
            log.warning("No OHLCV data for %s — returning neutral signal", ticker)
            return AnalystOutput(
                signal=0, confidence=0.0,
                summary="No price data available for technical analysis.",
                key_fact="Missing OHLCV data",
                reasoning="Cannot compute indicators without historical price data.",
                agent="technical", ticker=ticker, trade_date=trade_date,
                agent_call_id=None,
            )

        df_safe = _filter_ohlcv_before(ohlcv_df, trade_date)
        if len(df_safe) < 30:
            log.warning("Insufficient history for %s (%d rows) — returning neutral", ticker, len(df_safe))
            return AnalystOutput(
                signal=0, confidence=0.0,
                summary="Insufficient price history for indicator computation.",
                key_fact=f"Only {len(df_safe)} trading days available",
                reasoning="Need at least 30 rows for reliable indicator computation.",
                agent="technical", ticker=ticker, trade_date=trade_date,
                agent_call_id=None,
            )

        indicators = self._compute_indicators(df_safe)
        baseline_signal = self._compute_baseline(indicators)
        user_prompt = self._build_user_prompt(ticker, trade_date, indicators, market_regime, baseline_signal)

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
            agent="technical",
            ticker=ticker,
            trade_date=trade_date,
            agent_call_id=response.agent_call_id,
        )

    # -------------------------------------------------------------------
    # Indicator computation (Python only — no LLM)
    # -------------------------------------------------------------------

    @staticmethod
    def _compute_indicators(df: pd.DataFrame) -> dict:
        """Compute 14 technical indicators and return a dict of scalar values.

        Uses TA-Lib for all indicator calculations (lazy import).
        Returns only floats, ints, bools, strings, or "N/A".
        No DataFrame or Series objects are included.
        """
        import talib

        na_dict = {k: "N/A" for k in _ALL_INDICATOR_KEYS}
        na_dict["data_points"] = len(df)

        if len(df) < 30:
            return na_dict

        close = df["close"].values.astype(float)
        high = df["high"].values.astype(float)
        low = df["low"].values.astype(float)
        volume = df["volume"].values.astype(float)

        def _safe(val):
            """Return 'N/A' if val is NaN/None/inf, else the value itself."""
            if val is None:
                return "N/A"
            try:
                if math.isnan(val) or math.isinf(val):
                    return "N/A"
            except TypeError:
                pass
            return val

        # --- Scalar price fields ---
        latest_close = round(float(close[-1]), 2)
        prev_close = round(float(close[-2]), 2)
        price_change_1d = round((close[-1] - close[-2]) / close[-2] * 100, 3)

        if len(close) >= 6:
            price_change_5d = round((close[-1] - close[-6]) / close[-6] * 100, 3)
        else:
            price_change_5d = "N/A"

        high_20d = round(float(close[-20:].max()), 2) if len(close) >= 20 else "N/A"
        low_20d = round(float(close[-20:].min()), 2) if len(close) >= 20 else "N/A"

        # --- INDICATOR 1: RSI ---
        rsi_arr = talib.RSI(close, timeperiod=14)
        rsi_raw = _safe(rsi_arr[-1])
        rsi = round(rsi_raw, 1) if rsi_raw != "N/A" else "N/A"

        # --- INDICATOR 2: RSI Slope (3-period change) ---
        if rsi != "N/A" and len(rsi_arr) >= 4:
            rsi_prev = _safe(rsi_arr[-4])
            if rsi_prev != "N/A":
                rsi_slope = round(rsi_arr[-1] - rsi_arr[-4], 2)
            else:
                rsi_slope = "N/A"
        else:
            rsi_slope = "N/A"

        # --- INDICATOR 3: EMA9 ---
        ema9_arr = talib.EMA(close, timeperiod=9)
        ema9_raw = _safe(ema9_arr[-1])
        ema9 = round(ema9_raw, 2) if ema9_raw != "N/A" else "N/A"

        # --- INDICATOR 4: EMA21 ---
        ema21_arr = talib.EMA(close, timeperiod=21)
        ema21_raw = _safe(ema21_arr[-1])
        ema21 = round(ema21_raw, 2) if ema21_raw != "N/A" else "N/A"

        # --- INDICATOR 5: EMA Relation ---
        if ema9 != "N/A" and ema21 != "N/A":
            if ema9 > ema21 * 1.001:
                ema_relation = "bullish_cross"
            elif ema9 < ema21 * 0.999:
                ema_relation = "bearish_cross"
            else:
                ema_relation = "flat"
        else:
            ema_relation = "N/A"

        # --- INDICATOR 6: EMA Distance % ---
        if ema9 != "N/A" and ema21 != "N/A" and ema21 != 0:
            ema_distance_pct = round((ema9 - ema21) / ema21 * 100, 3)
        else:
            ema_distance_pct = "N/A"

        # --- INDICATOR 7: SMA50 ---
        sma50_arr = talib.SMA(close, timeperiod=50)
        sma50_raw = _safe(sma50_arr[-1])
        sma50 = round(sma50_raw, 2) if sma50_raw != "N/A" else "N/A"

        # --- INDICATOR 8: SMA200 ---
        sma200_arr = talib.SMA(close, timeperiod=200)
        sma200_raw = _safe(sma200_arr[-1])
        sma200 = round(sma200_raw, 2) if sma200_raw != "N/A" else "N/A"

        # --- INDICATOR 9: Golden Cross ---
        if sma50 != "N/A" and sma200 != "N/A":
            golden_cross = sma50 > sma200
        else:
            golden_cross = "N/A"

        # --- INDICATOR 10: ATR % ---
        atr_arr = talib.ATR(high, low, close, timeperiod=14)
        atr_raw = _safe(atr_arr[-1])
        if atr_raw != "N/A" and latest_close != 0:
            atr_pct = round(atr_raw / latest_close * 100, 3)
        else:
            atr_pct = "N/A"

        # --- INDICATOR 11: Bollinger Bands %B ---
        upper, middle, lower = talib.BBANDS(close, timeperiod=20, nbdevup=2, nbdevdn=2)
        upper_raw = _safe(upper[-1])
        lower_raw = _safe(lower[-1])
        if upper_raw != "N/A" and lower_raw != "N/A" and (upper_raw - lower_raw) != 0:
            bb_pct = round((close[-1] - lower_raw) / (upper_raw - lower_raw), 3)
        else:
            bb_pct = "N/A"

        # --- INDICATOR 12: Volume Ratio ---
        vol_sma_arr = talib.SMA(volume, timeperiod=20)
        vol_sma_raw = _safe(vol_sma_arr[-1])
        if vol_sma_raw != "N/A" and vol_sma_raw != 0:
            volume_ratio = round(volume[-1] / vol_sma_raw, 2)
        else:
            volume_ratio = "N/A"

        # --- INDICATOR 13: Volume State ---
        if volume_ratio != "N/A":
            if volume_ratio > 3.0:
                volume_state = "Extreme Surge"
            elif volume_ratio > 1.5:
                volume_state = "High"
            elif volume_ratio < 0.5:
                volume_state = "Low"
            else:
                volume_state = "Average"
        else:
            volume_state = "N/A"

        # --- INDICATOR 14: Market Regime ---
        if (ema_relation != "N/A" and price_change_5d != "N/A"
                and volume_state != "N/A" and rsi != "N/A"):
            if ema_relation == "bullish_cross" and price_change_5d > 0.1:
                regime = "trend_up"
            elif ema_relation == "bearish_cross" and price_change_5d < -0.1:
                regime = "trend_down"
            elif volume_state in ("High", "Extreme Surge") and (rsi > 70 or rsi < 30):
                regime = "volatile"
            else:
                regime = "sideways"
        else:
            regime = "N/A"

        return {
            "rsi": rsi,
            "rsi_slope": rsi_slope,
            "ema9": ema9,
            "ema21": ema21,
            "ema_relation": ema_relation,
            "ema_distance_pct": ema_distance_pct,
            "sma50": sma50,
            "sma200": sma200,
            "golden_cross": golden_cross,
            "atr_pct": atr_pct,
            "bb_pct": bb_pct,
            "volume_ratio": volume_ratio,
            "volume_state": volume_state,
            "regime": regime,
            "close": latest_close,
            "prev_close": prev_close,
            "price_change_1d": price_change_1d,
            "price_change_5d": price_change_5d,
            "high_20d": high_20d,
            "low_20d": low_20d,
            "data_points": len(df),
        }

    # -------------------------------------------------------------------
    # Baseline signal (deterministic Python rule — no LLM)
    # -------------------------------------------------------------------

    @staticmethod
    def _compute_baseline(indicators: dict) -> str:
        """Compute a deterministic rule-based signal: BUY, SELL, or HOLD.

        Passed to the LLM as a reference anchor. The LLM may agree or
        disagree but must cite evidence.
        """
        rsi = indicators.get("rsi")
        ema_relation = indicators.get("ema_relation")
        regime = indicators.get("regime")

        key_indicators = [rsi, ema_relation, regime]
        if any(v == "N/A" for v in key_indicators):
            return "HOLD"

        if ema_relation == "bullish_cross" and rsi < 70:
            return "BUY"
        if ema_relation == "bearish_cross" and rsi > 30:
            return "SELL"
        if regime == "trend_down" and rsi < 25:
            return "BUY"

        return "HOLD"

    # -------------------------------------------------------------------
    # Prompt formatting
    # -------------------------------------------------------------------

    @staticmethod
    def _build_user_prompt(
        ticker: str,
        trade_date: str,
        indicators: dict,
        market_regime: str,
        baseline_signal: str = "HOLD",
    ) -> str:
        """Format the user prompt with ticker context and computed indicators.

        Groups indicators into logical sections for LLM readability.
        """
        return (
            f"Ticker: {ticker}\n"
            f"Trade Date: {trade_date}\n"
            f"Market Regime: {market_regime}\n\n"
            f"PRICE ACTION:\n"
            f"  Close: {indicators.get('close', 'N/A')}  Prev: {indicators.get('prev_close', 'N/A')}\n"
            f"  1-day change: {indicators.get('price_change_1d', 'N/A')}%\n"
            f"  5-day change: {indicators.get('price_change_5d', 'N/A')}%\n"
            f"  20-day range: {indicators.get('low_20d', 'N/A')} – {indicators.get('high_20d', 'N/A')}\n\n"
            f"MOMENTUM:\n"
            f"  RSI(14): {indicators.get('rsi', 'N/A')}  |  RSI Slope(3): {indicators.get('rsi_slope', 'N/A')}\n"
            f"  BB%B: {indicators.get('bb_pct', 'N/A')}  (0=lower band, 1=upper band)\n\n"
            f"TREND:\n"
            f"  EMA9: {indicators.get('ema9', 'N/A')}  |  EMA21: {indicators.get('ema21', 'N/A')}\n"
            f"  EMA Relation: {indicators.get('ema_relation', 'N/A')}\n"
            f"  EMA Distance: {indicators.get('ema_distance_pct', 'N/A')}%\n"
            f"  SMA50: {indicators.get('sma50', 'N/A')}  |  SMA200: {indicators.get('sma200', 'N/A')}\n"
            f"  Golden Cross: {indicators.get('golden_cross', 'N/A')}\n\n"
            f"VOLATILITY:\n"
            f"  ATR%: {indicators.get('atr_pct', 'N/A')}\n\n"
            f"VOLUME:\n"
            f"  Volume Ratio: {indicators.get('volume_ratio', 'N/A')}x  ({indicators.get('volume_state', 'N/A')})\n\n"
            f"DERIVED:\n"
            f"  Market Regime: {indicators.get('regime', 'N/A')}\n\n"
            f"BASELINE REFERENCE (Python rule-based):\n"
            f"  Baseline Signal: {baseline_signal}\n"
            f"  (You may agree or disagree — cite your evidence)"
        )


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    log.info("TechnicalAnalyst loaded successfully")

    prompt_text, version = load_prompt("technical_analyst")
    log.info("Prompt loaded: %s (%d chars)", version, len(prompt_text))

    df_test = load_ohlcv("AAPL")
    if df_test is not None and not df_test.empty:
        indicators = TechnicalAnalyst._compute_indicators(df_test)

        assert isinstance(indicators, dict), "_compute_indicators must return dict"
        for key in _ALL_INDICATOR_KEYS:
            assert key in indicators, f"Missing indicator key: {key}"

        for key, val in indicators.items():
            assert not isinstance(val, (pd.Series, pd.DataFrame)), (
                f"Indicator '{key}' is a pandas object — must be a scalar"
            )

        log.info("All %d indicator keys present. Values:", len(indicators))
        for k, v in indicators.items():
            log.info("  %s = %s", k, v)

        baseline = TechnicalAnalyst._compute_baseline(indicators)
        log.info("Baseline signal: %s", baseline)

        user_prompt = TechnicalAnalyst._build_user_prompt(
            "AAPL", "2024-01-08", indicators, "NEUTRAL", baseline,
        )
        assert "Ticker: AAPL" in user_prompt
        assert "PRICE ACTION" in user_prompt
        assert "MOMENTUM" in user_prompt
        assert "TREND" in user_prompt
        assert "VOLATILITY" in user_prompt
        assert "VOLUME" in user_prompt
        assert "DERIVED" in user_prompt
        assert "BASELINE" in user_prompt
        assert isinstance(user_prompt, str), "_build_user_prompt must return str"
    else:
        log.warning("No AAPL cache — fetching minimal data for test")
        from pipeline.pipeline import fetch_ohlcv
        fetch_ohlcv(["AAPL"], "2023-06-01", "2024-01-10")
        df_test = load_ohlcv("AAPL")
        if df_test is not None:
            indicators = TechnicalAnalyst._compute_indicators(df_test)
            log.info("All %d indicator keys present.", len(indicators))
            for k, v in indicators.items():
                log.info("  %s = %s", k, v)

    log.info("technical_analyst.py self-test passed")
