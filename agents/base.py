"""
base.py — Abstract base class for all analyst agents.

Defines the AnalystAgent ABC, the three inter-agent data contracts
(AnalystOutput, ResearcherOutput, TraderDecision), and shared helpers
for LLM calls, JSON parsing, and value clamping.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# Ensure project root is on sys.path when run as a script
_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from dotenv import load_dotenv

from agents.llm_provider.llm_factory import get_provider
from config.loader import load_config, load_prompt
from db.db import (
    estimate_cost,
    get_cached_response,
    insert_agent_call,
    insert_cached_response,
    update_agent_call_parse_status,
)
from utils.json_logger import append_to_daily_log
from utils.llm_cache import compute_cache_key

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data contracts — the ONLY inter-agent interfaces
# ---------------------------------------------------------------------------


@dataclass
class AnalystOutput:
    """Output contract for all analyst agents (news, technical, fundamentals)."""

    signal: int            # -1 | 0 | 1
    confidence: float      # 0.0 – 1.0
    summary: str           # <= 3 sentences
    key_fact: str
    reasoning: str         # full CoT — never truncate
    agent: str             # "news" | "technical" | "fundamentals"
    ticker: str
    trade_date: str        # YYYY-MM-DD
    agent_call_id: int | None = None


@dataclass
class ResearcherOutput:
    """Output contract for bull and bear researchers."""

    side: str              # "bull" | "bear"
    reasoning: str         # full CoT — never truncate
    thesis: str            # 2-3 sentences
    conviction: int        # 1-10
    key_catalyst: str
    rebuttal: str
    suggested_hold_days: int  # 3-10
    ticker: str
    trade_date: str
    agent_call_id: int | None = None


@dataclass
class TraderDecision:
    """Output contract for the trader agent."""

    decision: str          # "BUY" | "SELL" | "HOLD"
    confidence: float      # 0.0-1.0
    primary_reason: str    # exactly 1 sentence
    hold_days: int         # 3-10
    reasoning: str         # full deliberation — never truncate
    ticker: str
    trade_date: str
    agent_call_id: int | None = None

# ---------------------------------------------------------------------------
# LLM response container
# ---------------------------------------------------------------------------


@dataclass
class LLMResponse:
    """Structured return value from _call_llm."""

    raw_text: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd: float
    agent_call_id: int


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_TOKENS = {
    "analyst":    1024,   # short structured output
    "researcher": 2048,   # long reasoning chain
    "trader":     1536,   # medium reasoning
}

# ---------------------------------------------------------------------------
# Abstract base agent
# ---------------------------------------------------------------------------


class AnalystAgent(ABC):
    """Abstract base for every agent that calls an LLM.

    Subclasses must implement ``analyze()`` and set ``agent_name``.
    """

    def __init__(self, agent_name: str) -> None:
        load_dotenv()
        self.agent_name = agent_name
        self._cfg = load_config()
        self._use_cache: bool = False
        self._backtest_mode: bool = False
        # Set by backtester to route DB writes to the backtest DB:
        self._db_path: Path | None = None
        self._backtest_run_id: int | None = None

    # -----------------------------------------------------------------------
    # LLM call with full logging
    # -----------------------------------------------------------------------

    def _get_model(self, role: str) -> str:
        """Return the model string for *role* based on the current mode.

        In backtest mode, returns from ``cfg["backtest_models"]`` (Gemini).
        Otherwise returns from ``cfg["models"]`` (Claude).
        """
        if self._backtest_mode:
            return self._cfg["backtest_models"][role]
        return self._cfg["models"][role]

    def _max_tokens(self, role: str = "analyst") -> int:
        return MAX_TOKENS.get(role, 1024)

    # -----------------------------------------------------------------------
    # LLM call with full logging
    # -----------------------------------------------------------------------

    def _call_llm(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str,
        *,
        prompt_version: str,
        ticker: str,
        trade_date: str,
        role: str = "analyst",
    ) -> LLMResponse:
        """Call the LLM provider, log to SQLite and JSON, return structured response.

        When ``self._use_cache`` is True (set by the backtester), responses
        are read from / written to the ``llm_response_cache`` table so that
        repeated backtest runs cost nothing.

        Raises ``RuntimeError`` when the provider returns an empty response.
        """
        cache_key: str | None = None

        if self._use_cache:
            cache_key = compute_cache_key(
                self.agent_name, prompt_version, ticker, trade_date, user_prompt,
            )
            cached = get_cached_response(cache_key, db_path=self._db_path)
            if cached is not None:
                log.debug("Cache HIT: %s %s %s", self.agent_name, ticker, trade_date)
                return self._build_cached_response(
                    cached, model, prompt_version, ticker, trade_date, user_prompt,
                )

        provider = get_provider(model)
        try:
            result = provider.call(system_prompt, user_prompt, model, self._max_tokens(role))
        except Exception as exc:
            append_to_daily_log({
                "ts": datetime.now(timezone.utc).isoformat(),
                "event": "llm_call_failed",
                "agent": self.agent_name,
                "model": model,
                "ticker": ticker,
                "trade_date": trade_date,
                "error_type": type(exc).__name__,
                "error": str(exc),
            })
            raise

        if not result.raw_text:
            append_to_daily_log({
                "ts": datetime.now(timezone.utc).isoformat(),
                "event": "llm_call_failed",
                "agent": self.agent_name,
                "model": model,
                "ticker": ticker,
                "trade_date": trade_date,
                "error_type": "EmptyResponse",
                "error": f"Provider returned empty response. Provider: {result.provider}, Model: {result.model}",
            })
            raise RuntimeError(
                f"LLM provider returned empty response for "
                f"{self.agent_name} {ticker} {trade_date}. "
                f"Provider: {result.provider}, Model: {result.model}"
            )

        raw_text = result.raw_text
        input_tokens = result.input_tokens
        output_tokens = result.output_tokens
        elapsed_ms = result.latency_ms
        cost_usd = estimate_cost(model, input_tokens, output_tokens)

        if cache_key is not None:
            insert_cached_response(
                cache_key=cache_key,
                agent=self.agent_name,
                prompt_version=prompt_version,
                ticker=ticker,
                trade_date=trade_date,
                model=model,
                raw_response=raw_text,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                db_path=self._db_path,
            )

        agent_call_id = insert_agent_call(
            agent=self.agent_name,
            model=model,
            prompt_version=prompt_version,
            ticker=ticker,
            trade_date=trade_date,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=elapsed_ms,
            cost_usd=cost_usd,
            raw_prompt=user_prompt,
            raw_response=raw_text,
            parsed_output="",
            backtest_run_id=self._backtest_run_id,
            db_path=self._db_path,
        )

        append_to_daily_log({
            "ts": datetime.now(timezone.utc).isoformat(),
            "agent": self.agent_name,
            "model": model,
            "prompt_version": prompt_version,
            "ticker": ticker,
            "trade_date": trade_date,
            "latency_ms": elapsed_ms,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
            "raw_prompt": user_prompt,
            "raw_response": raw_text,
        })

        return LLMResponse(
            raw_text=raw_text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=elapsed_ms,
            cost_usd=cost_usd,
            agent_call_id=agent_call_id,
        )

    def _build_cached_response(
        self,
        cached: dict,
        model: str,
        prompt_version: str,
        ticker: str,
        trade_date: str,
        user_prompt: str,
    ) -> LLMResponse:
        """Reconstruct an LLMResponse from a cache row, logging at zero cost."""
        raw_text = cached["raw_response"]
        input_tokens = cached.get("input_tokens", 0) or 0
        output_tokens = cached.get("output_tokens", 0) or 0

        agent_call_id = insert_agent_call(
            agent=self.agent_name,
            model=model,
            prompt_version=prompt_version,
            ticker=ticker,
            trade_date=trade_date,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=0,
            cost_usd=0.0,
            raw_prompt=user_prompt,
            raw_response=raw_text,
            parsed_output="from_cache=True",
            backtest_run_id=self._backtest_run_id,
            db_path=self._db_path,
        )

        append_to_daily_log({
            "ts": datetime.now(timezone.utc).isoformat(),
            "agent": self.agent_name,
            "model": model,
            "prompt_version": prompt_version,
            "ticker": ticker,
            "trade_date": trade_date,
            "latency_ms": 0,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": 0.0,
            "raw_prompt": user_prompt,
            "raw_response": raw_text,
            "from_cache": True,
        })

        return LLMResponse(
            raw_text=raw_text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=0,
            cost_usd=0.0,
            agent_call_id=agent_call_id,
        )

    # -----------------------------------------------------------------------
    # Parsing & clamping helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def _parse_json(text: str) -> dict:
        """Extract a JSON object from LLM text, handling fenced code blocks."""
        import re
        import json

        # Strip ```json or ``` fences
        text = re.sub(
            r'^```(?:json)?\s*\n?(.*?)\n?```\s*$', 
            r'\1', 
            text.strip(), 
            flags=re.DOTALL
        )
        # Also handle inline fences
        text = text.strip()
        if text.startswith('```'):
            text = re.sub(r'^```[a-z]*\n?', '', text)
            text = re.sub(r'\n?```$', '', text)

        parsed = {}
        brace_match = re.search(r"\{.*\}", text, re.DOTALL)
        if brace_match:
            try:
                parsed = json.loads(brace_match.group(0))
            except json.JSONDecodeError:
                pass

        if not parsed:
            # Simple heuristic to close un-terminated JSON if it looks truncated
            temp_text = text.strip()
            
            # If it starts with { but doesn't end with }, try to fix it
            if temp_text.startswith('{') and not temp_text.endswith('}'):
                # Handle un-terminated string first
                # Count quotes — if odd, add one
                if temp_text.count('"') % 2 != 0:
                    temp_text += '"'
                
                # Add closing braces until it parses or we hit a limit
                for _ in range(5):
                    try:
                        parsed = json.loads(temp_text + '}')
                        text = temp_text + '}' # Update text for logging
                        log.info("REPAIRED truncated JSON by adding closing brace")
                        break
                    except:
                        temp_text += '}'
            
            if not parsed:
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError as exc:
                    log.warning("RAW RESPONSE THAT FAILED PARSING: %s", text[:500])
                    log.error("Failed to parse JSON from LLM response: %s", exc)
                    return {}

        def _is_truncated(val: str) -> bool:
            stripped = val.strip()
            # Truncated if ends mid-sentence (no . ! ? or })
            return len(stripped) > 100 and stripped[-1] not in '.!?}"\'0123456789'

        # Check for truncation in key fields
        reasoning = parsed.get("reasoning", "")
        if isinstance(reasoning, str) and _is_truncated(reasoning):
            log.warning("TRUNCATION DETECTED in reasoning field: %s", reasoning[-50:])

        def _flatten_if_dict(val) -> str:
            if isinstance(val, dict):
                import json
                return json.dumps(val)
            if isinstance(val, list):
                import json  
                return json.dumps(val)
            return str(val) if val is not None else ""

        fields_to_flatten = [
            "summary", "key_fact", "reasoning", 
            "thesis", "key_catalyst", "rebuttal", "primary_reason"
        ]
        for field in fields_to_flatten:
            if field in parsed:
                parsed[field] = _flatten_if_dict(parsed[field])

        return parsed

    def _parse_json_and_flag(self, text: str, agent_call_id: int) -> dict:
        """Parse LLM response JSON and record parse status in the DB.

        Wraps :meth:`_parse_json` and calls
        :func:`update_agent_call_parse_status` so the ``agent_calls``
        row accurately reflects whether the response was parseable.

        Subclasses should call this instead of ``_parse_json`` directly
        when they have an ``agent_call_id`` from the preceding
        ``_call_llm`` response.
        """
        parsed = self._parse_json(text)
        failed = not parsed  # empty dict == parse failure
        update_agent_call_parse_status(agent_call_id, failed)
        return parsed

    @staticmethod
    def _clamp_confidence(val: float | int | str) -> float:
        """Clamp a confidence value to [0.0, 1.0]."""
        try:
            return max(0.0, min(1.0, float(val)))
        except (ValueError, TypeError):
            log.warning("Invalid confidence value '%s', defaulting to 0.0", val)
            return 0.0

    @staticmethod
    def _clamp_signal(val: int | float | str) -> int:
        """Clamp a signal value to {-1, 0, 1}."""
        try:
            return max(-1, min(1, int(float(val))))
        except (ValueError, TypeError):
            log.warning("Invalid signal value '%s', defaulting to 0", val)
            return 0

    # -----------------------------------------------------------------------
    # Abstract interface
    # -----------------------------------------------------------------------

    @abstractmethod
    def analyze(self, ticker: str, trade_date: str, **kwargs: object) -> AnalystOutput:
        """Run analysis for a ticker on a given date. Subclasses must implement."""
        ...


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    log.info("AnalystAgent base class loaded successfully")

    log.info("_clamp_signal(2) = %d", AnalystAgent._clamp_signal(2))
    log.info("_clamp_signal(-5) = %d", AnalystAgent._clamp_signal(-5))
    log.info("_clamp_confidence(1.5) = %.1f", AnalystAgent._clamp_confidence(1.5))
    log.info("_clamp_confidence(-0.3) = %.1f", AnalystAgent._clamp_confidence(-0.3))

    test_text = 'Here is the result:\n```json\n{"signal": 1, "confidence": 0.85}\n```'
    parsed = AnalystAgent._parse_json(test_text)
    assert parsed == {"signal": 1, "confidence": 0.85}, f"Unexpected parse result: {parsed}"
    log.info("_parse_json extracted valid dict")

    log.info("base.py self-test passed")
