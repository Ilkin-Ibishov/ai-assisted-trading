"""
test_llm_provider.py — Unit tests for the LLM provider abstraction layer.

Tests cover the ABC enforcement, factory routing, instance caching,
missing API key validation, and the _get_model() backtest mode switch.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.llm_provider.base_llm import BaseLLMProvider, LLMCallResult


# ---------------------------------------------------------------------------
# Test 1 — BaseLLMProvider is abstract
# ---------------------------------------------------------------------------

def test_base_llm_cannot_be_instantiated():
    """Instantiating the ABC directly must raise TypeError."""
    with pytest.raises(TypeError):
        BaseLLMProvider()


# ---------------------------------------------------------------------------
# Test 2 — LLMCallResult fields
# ---------------------------------------------------------------------------

def test_llm_call_result_dataclass_fields():
    """All fields are accessible and have the correct types."""
    r = LLMCallResult(
        raw_text="hello",
        input_tokens=10,
        output_tokens=5,
        latency_ms=200,
        model="claude-haiku-4-5-20251001",
        provider="anthropic",
    )
    assert r.raw_text == "hello"
    assert isinstance(r.input_tokens, int)
    assert isinstance(r.output_tokens, int)
    assert isinstance(r.latency_ms, int)
    assert r.model == "claude-haiku-4-5-20251001"
    assert r.provider == "anthropic"


# ---------------------------------------------------------------------------
# Test 3 — Factory returns AnthropicLLM for Claude models
# ---------------------------------------------------------------------------

def test_factory_returns_anthropic_for_claude_model():
    """get_provider('claude-...') should return an AnthropicLLM instance."""
    from agents.llm_provider import llm_factory
    llm_factory._instances.clear()

    with patch("agents.llm_provider.anthropic_llm.AnthropicLLM.__init__", return_value=None):
        from agents.llm_provider.anthropic_llm import AnthropicLLM
        provider = llm_factory.get_provider("claude-haiku-4-5-20251001")
        assert isinstance(provider, AnthropicLLM)

    llm_factory._instances.clear()


# ---------------------------------------------------------------------------
# Test 4 — Factory returns GeminiLLM for Gemini models
# ---------------------------------------------------------------------------

def test_factory_returns_gemini_for_gemini_model():
    """get_provider('gemini-...') should return a GeminiLLM instance."""
    from agents.llm_provider import llm_factory
    llm_factory._instances.clear()

    with patch("agents.llm_provider.gemini_llm.GeminiLLM.__init__", return_value=None):
        from agents.llm_provider.gemini_llm import GeminiLLM
        provider = llm_factory.get_provider("gemini-1.5-flash")
        assert isinstance(provider, GeminiLLM)

    llm_factory._instances.clear()


# ---------------------------------------------------------------------------
# Test 5 — Factory raises for unknown model prefix
# ---------------------------------------------------------------------------

def test_factory_raises_for_unknown_model():
    """get_provider('gpt-4o') must raise ValueError containing the model name."""
    from agents.llm_provider.llm_factory import get_provider
    with pytest.raises(ValueError, match="gpt-4o"):
        get_provider("gpt-4o")


# ---------------------------------------------------------------------------
# Test 6 — Factory caches provider instances
# ---------------------------------------------------------------------------

def test_factory_caches_provider_instances():
    """Two calls with Gemini models should return the exact same object."""
    from agents.llm_provider import llm_factory
    llm_factory._instances.clear()

    with patch("agents.llm_provider.gemini_llm.GeminiLLM.__init__", return_value=None) as mock_init:
        p1 = llm_factory.get_provider("gemini-1.5-flash")
        p2 = llm_factory.get_provider("gemini-2.0-flash")

    assert p1 is p2
    assert mock_init.call_count == 1

    llm_factory._instances.clear()


# ---------------------------------------------------------------------------
# Test 7 — AnthropicLLM raises on missing API key
# ---------------------------------------------------------------------------

def test_anthropic_llm_missing_key_raises():
    """AnthropicLLM() must raise EnvironmentError when key is absent."""
    from agents.llm_provider.anthropic_llm import AnthropicLLM

    env = os.environ.copy()
    env.pop("ANTHROPIC_API_KEY", None)
    with patch.dict(os.environ, env, clear=True):
        with pytest.raises(EnvironmentError, match="ANTHROPIC_API_KEY"):
            AnthropicLLM()


# ---------------------------------------------------------------------------
# Test 8 — GeminiLLM raises on missing API key
# ---------------------------------------------------------------------------

def test_gemini_llm_missing_key_raises():
    """GeminiLLM() must raise EnvironmentError when key is absent."""
    from agents.llm_provider.gemini_llm import GeminiLLM

    env = os.environ.copy()
    env.pop("GEMINI_API_KEY", None)
    with patch.dict(os.environ, env, clear=True):
        with pytest.raises(EnvironmentError, match="GEMINI_API_KEY"):
            GeminiLLM()


# ---------------------------------------------------------------------------
# Test 9 — _get_model returns backtest models when _backtest_mode=True
# ---------------------------------------------------------------------------

def test_get_model_returns_backtest_models_when_backtest_mode():
    """With _backtest_mode=True, _get_model should return Gemini model."""
    from agents.news_analyst import NewsAnalyst

    agent = NewsAnalyst.__new__(NewsAnalyst)
    agent.agent_name = "news_analyst"
    agent._cfg = {
        "models": {"analyst": "claude-haiku-4-5-20251001"},
        "backtest_models": {"analyst": "gemini-2.0-flash"},
    }
    agent._backtest_mode = True
    agent._use_cache = False

    assert agent._get_model("analyst") == "gemini-2.0-flash"


# ---------------------------------------------------------------------------
# Test 10 — _get_model returns live models when _backtest_mode=False
# ---------------------------------------------------------------------------

def test_get_model_returns_live_models_when_backtest_mode_off():
    """With _backtest_mode=False, _get_model should return Claude model."""
    from agents.news_analyst import NewsAnalyst

    agent = NewsAnalyst.__new__(NewsAnalyst)
    agent.agent_name = "news_analyst"
    agent._cfg = {
        "models": {"analyst": "claude-haiku-4-5-20251001"},
        "backtest_models": {"analyst": "gemini-2.0-flash"},
    }
    agent._backtest_mode = False
    agent._use_cache = False

    assert agent._get_model("analyst") == "claude-haiku-4-5-20251001"


# ---------------------------------------------------------------------------
# Test 11 — anthropic is not imported at module load of agents.base
# ---------------------------------------------------------------------------

def test_anthropic_provider_isolation():
    """agents/base.py must not import 'anthropic' at the module level.

    This verifies that the SDK import is isolated inside
    agents/llm_provider/anthropic_llm.py and lazily loaded by the factory.
    """
    import importlib
    import agents.base as base_mod
    source = Path(base_mod.__file__).read_text(encoding="utf-8")

    assert "import anthropic" not in source, (
        "agents/base.py must not contain 'import anthropic' — "
        "the SDK import belongs in agents/llm_provider/anthropic_llm.py only."
    )
