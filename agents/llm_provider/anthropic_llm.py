"""
anthropic_llm.py — Anthropic Claude provider implementation.

This is the ONLY file in the project that may import the anthropic SDK.
"""

from __future__ import annotations

import logging
import os
import time

from agents.llm_provider.base_llm import BaseLLMProvider, LLMCallResult

log = logging.getLogger(__name__)

import anthropic


class AnthropicLLM(BaseLLMProvider):
    """LLM provider wrapping the Anthropic Messages API."""

    def __init__(self) -> None:
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise EnvironmentError(
                "ANTHROPIC_API_KEY not set. "
                "Add it to .env or export it in your shell."
            )
        self._client = anthropic.Anthropic(api_key=api_key)

    def call(
        self,
        system: str,
        user: str,
        model: str,
        max_tokens: int = 4096,
    ) -> LLMCallResult:
        """Call Claude via the Anthropic SDK. Never raises."""
        start = time.monotonic()
        try:
            response = self._client.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            log.error("Anthropic API error (model=%s): %s", model, exc)
            return LLMCallResult(
                raw_text="",
                input_tokens=0,
                output_tokens=0,
                latency_ms=elapsed_ms,
                model=model,
                provider="anthropic",
            )

        elapsed_ms = int((time.monotonic() - start) * 1000)
        return LLMCallResult(
            raw_text=response.content[0].text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            latency_ms=elapsed_ms,
            model=model,
            provider="anthropic",
        )
