"""
test_researchers.py — Unit tests for bull and bear researcher agents.

All LLM calls are mocked via mock_llm_response fixture + patch.object.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.bull_researcher import BullResearcher
from agents.bear_researcher import BearResearcher
from agents.base import ResearcherOutput


def _valid_bull_json(**overrides) -> str:
    data = {
        "reasoning": "Strong bullish signals across all analysts",
        "thesis": "AAPL shows strong momentum with positive catalysts",
        "conviction": 8,
        "key_catalyst": "Revenue acceleration",
        "bear_rebuttal": "Valuation concerns are offset by growth",
        "suggested_hold_days": 7,
    }
    data.update(overrides)
    return json.dumps(data)


def _valid_bear_json(**overrides) -> str:
    data = {
        "reasoning": "Bearish signals with deteriorating fundamentals",
        "thesis": "AAPL faces headwinds from slowing growth",
        "conviction": 7,
        "key_catalyst": "Revenue deceleration",
        "bull_rebuttal": "Growth story is already priced in",
        "suggested_hold_days": 5,
    }
    data.update(overrides)
    return json.dumps(data)


def _run_bull(mock_llm_response, json_str: str) -> ResearcherOutput:
    agent = BullResearcher()
    fake = mock_llm_response(json_str)
    with patch.object(agent, "_call_llm", return_value=fake):
        return agent.analyze("AAPL", "2024-03-15")


def _run_bear(mock_llm_response, json_str: str) -> ResearcherOutput:
    agent = BearResearcher()
    fake = mock_llm_response(json_str)
    with patch.object(agent, "_call_llm", return_value=fake):
        return agent.analyze("AAPL", "2024-03-15")


# ═══════════════════════════════════════════════════════════════
# Side assignment
# ═══════════════════════════════════════════════════════════════


def test_bull_researcher_output_side_is_bull(mock_llm_response):
    result = _run_bull(mock_llm_response, _valid_bull_json())
    assert result.side == "bull"


def test_bear_researcher_output_side_is_bear(mock_llm_response):
    result = _run_bear(mock_llm_response, _valid_bear_json())
    assert result.side == "bear"


# ═══════════════════════════════════════════════════════════════
# Conviction clamping
# ═══════════════════════════════════════════════════════════════


def test_conviction_clamped_above_10(mock_llm_response):
    result = _run_bull(mock_llm_response, _valid_bull_json(conviction=15))
    assert result.conviction == 10


def test_conviction_clamped_below_1(mock_llm_response):
    result = _run_bull(mock_llm_response, _valid_bull_json(conviction=-3))
    assert result.conviction == 1


# ═══════════════════════════════════════════════════════════════
# Hold days clamping
# ═══════════════════════════════════════════════════════════════


def test_hold_days_clamped_below_3(mock_llm_response):
    result = _run_bear(mock_llm_response, _valid_bear_json(suggested_hold_days=0))
    assert result.suggested_hold_days == 3


def test_hold_days_clamped_above_10(mock_llm_response):
    result = _run_bear(mock_llm_response, _valid_bear_json(suggested_hold_days=20))
    assert result.suggested_hold_days == 10


# ═══════════════════════════════════════════════════════════════
# Rebuttal field mapping
# ═══════════════════════════════════════════════════════════════


def test_bear_researcher_maps_bull_rebuttal_to_rebuttal_field(mock_llm_response):
    rebuttal_text = "Bull case ignores macro headwinds"
    result = _run_bear(mock_llm_response, _valid_bear_json(bull_rebuttal=rebuttal_text))
    assert result.rebuttal == rebuttal_text


def test_bull_researcher_maps_bear_rebuttal_to_rebuttal_field(mock_llm_response):
    rebuttal_text = "Bear case overstates valuation risk"
    result = _run_bull(mock_llm_response, _valid_bull_json(bear_rebuttal=rebuttal_text))
    assert result.rebuttal == rebuttal_text


# ═══════════════════════════════════════════════════════════════
# Reasoning preservation
# ═══════════════════════════════════════════════════════════════


def test_reasoning_stored_at_full_length(mock_llm_response):
    long_reasoning = "A" * 2000
    result = _run_bull(mock_llm_response, _valid_bull_json(reasoning=long_reasoning))
    assert len(result.reasoning) == 2000


# ═══════════════════════════════════════════════════════════════
# Error resilience
# ═══════════════════════════════════════════════════════════════


def test_invalid_json_does_not_raise(mock_llm_response):
    result = _run_bull(mock_llm_response, "this is not valid json at all")
    assert isinstance(result, ResearcherOutput)
    assert result.side == "bull"
    assert 1 <= result.conviction <= 10


def test_missing_conviction_key_does_not_raise(mock_llm_response):
    incomplete_json = json.dumps({
        "reasoning": "Some analysis",
        "thesis": "Some thesis",
        "key_catalyst": "A catalyst",
        "bear_rebuttal": "A rebuttal",
        "suggested_hold_days": 5,
    })
    result = _run_bull(mock_llm_response, incomplete_json)
    assert isinstance(result, ResearcherOutput)
    assert 1 <= result.conviction <= 10
