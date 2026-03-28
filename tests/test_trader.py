"""
test_trader.py — Unit tests for the Trader agent.

All LLM calls are mocked via mock_llm_response fixture + patch.object.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from unittest.mock import patch

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.trader import Trader
from agents.base import TraderDecision


def _valid_trader_json(**overrides) -> str:
    data = {
        "decision": "BUY",
        "confidence": 0.72,
        "primary_reason": "Strong convergence across all evidence.",
        "hold_days": 5,
        "reasoning": "Step-by-step deliberation leading to BUY.",
    }
    data.update(overrides)
    return json.dumps(data)


def _run_trader(
    mock_llm_response,
    json_str: str,
    *,
    bull_thesis: dict | None = None,
    bear_thesis: dict | None = None,
) -> TraderDecision:
    if bull_thesis is None:
        bull_thesis = {"conviction": 8, "thesis": "Strong momentum.",
                       "key_catalyst": "Revenue beat", "rebuttal": "Fair value",
                       "suggested_hold_days": 7, "reasoning": "Bullish."}
    if bear_thesis is None:
        bear_thesis = {"conviction": 5, "thesis": "Slowing growth.",
                       "key_catalyst": "Margin pressure", "rebuttal": "Priced in",
                       "suggested_hold_days": 5, "reasoning": "Bearish."}
    agent = Trader()
    fake = mock_llm_response(json_str)
    with patch.object(agent, "_call_llm", return_value=fake):
        return agent.analyze(
            "AAPL", "2024-03-15",
            bull_thesis=bull_thesis,
            bear_thesis=bear_thesis,
        )


# ═══════════════════════════════════════════════════════════════
# Decision validation
# ═══════════════════════════════════════════════════════════════


def test_decision_values_are_valid(mock_llm_response):
    for decision in ("BUY", "SELL", "HOLD"):
        result = _run_trader(mock_llm_response, _valid_trader_json(decision=decision))
        assert result.decision == decision


def test_invalid_decision_forced_to_hold(mock_llm_response, caplog):
    with caplog.at_level(logging.WARNING):
        result = _run_trader(
            mock_llm_response,
            _valid_trader_json(decision="STRONG_BUY"),
        )
    assert result.decision == "HOLD"
    assert any("Invalid decision" in r.message for r in caplog.records)


# ═══════════════════════════════════════════════════════════════
# Confidence threshold guard
# ═══════════════════════════════════════════════════════════════


def test_confidence_below_threshold_forced_to_hold(mock_llm_response):
    result = _run_trader(
        mock_llm_response,
        _valid_trader_json(decision="BUY", confidence=0.45),
    )
    assert result.decision == "HOLD"


def test_confidence_at_threshold_not_overridden(mock_llm_response):
    result = _run_trader(
        mock_llm_response,
        _valid_trader_json(decision="BUY", confidence=0.50),
    )
    assert result.decision == "BUY"


# ═══════════════════════════════════════════════════════════════
# Conviction guard
# ═══════════════════════════════════════════════════════════════


def test_both_low_conviction_forced_to_hold(mock_llm_response):
    result = _run_trader(
        mock_llm_response,
        _valid_trader_json(decision="BUY", confidence=0.75),
        bull_thesis={"conviction": 4},
        bear_thesis={"conviction": 3},
    )
    assert result.decision == "HOLD"


def test_one_low_conviction_not_overridden(mock_llm_response):
    result = _run_trader(
        mock_llm_response,
        _valid_trader_json(decision="BUY", confidence=0.70),
        bull_thesis={"conviction": 4},
        bear_thesis={"conviction": 7},
    )
    assert result.decision == "BUY"


# ═══════════════════════════════════════════════════════════════
# Conviction delta gate
# ═══════════════════════════════════════════════════════════════


def test_tied_conviction_forced_to_hold(mock_llm_response):
    """bull=7, bear=7 (delta=0) → must be HOLD regardless of LLM output."""
    result = _run_trader(
        mock_llm_response,
        _valid_trader_json(decision="BUY", confidence=0.72),
        bull_thesis={"conviction": 7},
        bear_thesis={"conviction": 7},
    )
    assert result.decision == "HOLD"


def test_delta_one_forced_to_hold(mock_llm_response):
    """bull=7, bear=6 (delta=1) → must be HOLD."""
    result = _run_trader(
        mock_llm_response,
        _valid_trader_json(decision="BUY", confidence=0.72),
        bull_thesis={"conviction": 7},
        bear_thesis={"conviction": 6},
    )
    assert result.decision == "HOLD"


def test_delta_two_passes_through(mock_llm_response):
    """bull=8, bear=6 (delta=2) → BUY allowed (delta >= min_conviction_delta)."""
    result = _run_trader(
        mock_llm_response,
        _valid_trader_json(decision="BUY", confidence=0.72),
        bull_thesis={"conviction": 8},
        bear_thesis={"conviction": 6},
    )
    assert result.decision == "BUY"


def test_conviction_delta_configurable(mock_llm_response):
    """min_conviction_delta from config is respected — set to 3, delta=2 → HOLD."""
    agent = Trader()
    agent._cfg = {**agent._cfg, "risk": {**agent._cfg.get("risk", {}), "min_conviction_delta": 3}}
    fake = mock_llm_response(_valid_trader_json(decision="BUY", confidence=0.72))
    with patch.object(agent, "_call_llm", return_value=fake):
        result = agent.analyze(
            "AAPL", "2024-03-15",
            bull_thesis={"conviction": 8},
            bear_thesis={"conviction": 6},
        )
    assert result.decision == "HOLD"


# ═══════════════════════════════════════════════════════════════
# Reasoning preservation
# ═══════════════════════════════════════════════════════════════


def test_reasoning_never_truncated(mock_llm_response):
    long_reasoning = "R" * 3000
    result = _run_trader(
        mock_llm_response,
        _valid_trader_json(reasoning=long_reasoning),
    )
    assert len(result.reasoning) == 3000


# ═══════════════════════════════════════════════════════════════
# Hold days clamping
# ═══════════════════════════════════════════════════════════════


def test_hold_days_clamped_to_3_10(mock_llm_response):
    result_low = _run_trader(
        mock_llm_response, _valid_trader_json(hold_days=0),
    )
    assert result_low.hold_days == 3

    result_high = _run_trader(
        mock_llm_response, _valid_trader_json(hold_days=15),
    )
    assert result_high.hold_days == 10


# ═══════════════════════════════════════════════════════════════
# Error resilience
# ═══════════════════════════════════════════════════════════════


def test_invalid_json_returns_hold(mock_llm_response):
    result = _run_trader(mock_llm_response, "not valid json")
    assert result.decision == "HOLD"
    assert result.confidence == 0.0


# ═══════════════════════════════════════════════════════════════
# Type check
# ═══════════════════════════════════════════════════════════════


def test_output_is_trader_decision_dataclass(mock_llm_response):
    result = _run_trader(mock_llm_response, _valid_trader_json())
    assert isinstance(result, TraderDecision)
