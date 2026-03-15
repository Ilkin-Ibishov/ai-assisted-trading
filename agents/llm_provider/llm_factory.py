"""
llm_factory.py — Factory for LLM provider instances.

Mirrors broker_factory.py: infers provider from the model string prefix,
uses lazy imports to avoid requiring both SDKs to be installed, and
caches instances so each provider type is created at most once.
"""

from __future__ import annotations

import logging

from agents.llm_provider.base_llm import BaseLLMProvider

log = logging.getLogger(__name__)

_instances: dict[str, BaseLLMProvider] = {}


def get_provider(model: str) -> BaseLLMProvider:
    """Return an LLM provider instance for the given model string.

    Provider is inferred from the model prefix:
      - ``claude-*``  -> AnthropicLLM
      - ``gemini-*``  -> GeminiLLM

    Instances are cached per provider type so only one client is
    created per process lifetime.

    Raises:
        ValueError: If the model prefix is not recognized.
    """
    if model.startswith("claude-"):
        provider_key = "anthropic"
    elif model.startswith("gemini-"):
        provider_key = "gemini"
    else:
        raise ValueError(
            f"Unknown model '{model}'. "
            f"Supported prefixes: 'claude-' (Anthropic), 'gemini-' (Google)."
        )

    if provider_key in _instances:
        return _instances[provider_key]

    if provider_key == "anthropic":
        from agents.llm_provider.anthropic_llm import AnthropicLLM
        instance: BaseLLMProvider = AnthropicLLM()
    else:
        from agents.llm_provider.gemini_llm import GeminiLLM
        instance = GeminiLLM()

    _instances[provider_key] = instance
    log.info("Created %s LLM provider for model '%s'", provider_key, model)
    return instance
