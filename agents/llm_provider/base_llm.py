"""
base_llm.py — Abstract base class for LLM providers.

Mirrors the broker abstraction pattern: one ABC defines the interface,
concrete implementations live in their own files with SDK imports
isolated to that single file.

Rules:
- Each provider SDK (anthropic, google-generativeai) is imported in
  exactly ONE file.  No other module may import the SDK directly.
- Providers never raise on API errors — they return an LLMCallResult
  with raw_text="" and the error already logged.
- The factory (llm_factory.py) uses lazy imports so missing SDKs
  only cause errors when that specific provider is requested.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class LLMCallResult:
    """Structured return value from a provider call."""

    raw_text: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    model: str
    provider: str


class BaseLLMProvider(ABC):
    """Abstract base for all LLM provider implementations."""

    @abstractmethod
    def call(
        self,
        system: str,
        user: str,
        model: str,
        max_tokens: int = 4096,
    ) -> LLMCallResult:
        """Send a prompt to the LLM and return the result.

        Implementations must:
        - Never raise unhandled exceptions.
        - Return LLMCallResult(raw_text="") on failure with latency_ms
          measured even on error.
        - Always populate input_tokens and output_tokens (estimate from
          text length if the API does not provide them).
        """
        ...
