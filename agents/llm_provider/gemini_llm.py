"""
gemini_llm.py — Google Gemini provider implementation.

This is the ONLY file in the project that may import the google-genai SDK.
"""

from __future__ import annotations

import logging
import os
import time

from agents.llm_provider.base_llm import BaseLLMProvider, LLMCallResult

log = logging.getLogger(__name__)

from google import genai
from google.genai import types

GEMINI_MODEL_MAP: dict[str, str] = {
    "gemini-1.5-flash": "gemini-1.5-flash",
    "gemini-1.5-pro": "gemini-1.5-pro",
    "gemini-2.0-flash": "gemini-2.0-flash",
    "gemini-2.5-flash": "gemini-2.5-flash",
    "gemini-2.5-pro": "gemini-2.5-pro",
}

# Free tier: 15 RPM → ~4 s between calls.  Set to 0 on paid tier.
GEMINI_RATE_LIMIT_SLEEP_SEC: float = float(
    os.getenv("GEMINI_RATE_LIMIT_SLEEP", "4.0")
)

_RETRY_WAIT_SEC: float = 60.0


class GeminiLLM(BaseLLMProvider):
    """LLM provider wrapping the Google Generative AI SDK."""

    def __init__(self) -> None:
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise EnvironmentError(
                "GEMINI_API_KEY not set. "
                "Add it to .env or export it in your shell."
            )
        self._client = genai.Client(api_key=api_key)

    def call(
        self,
        system: str,
        user: str,
        model: str,
        max_tokens: int = 4096,
    ) -> LLMCallResult:
        """Call Gemini via the Google GenAI SDK. Retries once on 429."""
        resolved_model = GEMINI_MODEL_MAP.get(model)
        if resolved_model is None:
            log.warning(
                "Model '%s' not in GEMINI_MODEL_MAP — using as-is", model,
            )
            resolved_model = model

        full_prompt = f"{system}\n\n{user}"

        result = self._attempt_call(resolved_model, full_prompt, max_tokens)

        if result is None:
            return LLMCallResult(
                raw_text="",
                input_tokens=0,
                output_tokens=0,
                latency_ms=0,
                model=resolved_model,
                provider="gemini",
            )

        return result

    def _attempt_call(
        self,
        resolved_model: str,
        full_prompt: str,
        max_tokens: int,
    ) -> LLMCallResult | None:
        """Fire the API call, retrying once on 429 rate-limit errors."""
        config_kwargs = {
            "max_output_tokens": max_tokens,
            "thinking_config": types.ThinkingConfig(thinking_budget=0),
        }
        if "json" in full_prompt.lower():
            config_kwargs["response_mime_type"] = "application/json"

        for attempt in range(2):
            start = time.monotonic()
            try:
                response = self._client.models.generate_content(
                    model=resolved_model,
                    contents=full_prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
            except Exception as exc:
                elapsed_ms = int((time.monotonic() - start) * 1000)
                if self._is_rate_limit(exc) and attempt == 0:
                    log.warning(
                        "Gemini 429 rate-limited (model=%s) — "
                        "waiting %.0fs before retry",
                        resolved_model,
                        _RETRY_WAIT_SEC,
                    )
                    time.sleep(_RETRY_WAIT_SEC)
                    continue
                log.error(
                    "Gemini API error (model=%s): %s", resolved_model, exc,
                )
                return LLMCallResult(
                    raw_text="",
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=elapsed_ms,
                    model=resolved_model,
                    provider="gemini",
                )

            elapsed_ms = int((time.monotonic() - start) * 1000)
            raw_text = response.text if response.text else ""

            # Log finish reason and candidate info
            finish_reason = "UNKNOWN"
            try:
                if response.candidates and len(response.candidates) > 0:
                    finish_reason = response.candidates[0].finish_reason
            except Exception:
                pass
            
            # Extract detailed usage metadata
            meta_str = ""
            thinking_tokens = 0
            try:
                meta = response.usage_metadata
                thinking_tokens = getattr(meta, 'thinking_token_count', 0) or 0
                meta_str = f"prompt={meta.prompt_token_count}, candidates={meta.candidates_token_count}, total={meta.total_token_count}, thinking={thinking_tokens}"
            except Exception:
                pass

            if thinking_tokens > 0:
                log.warning(
                    "Gemini THINKING DETECTED: %d tokens used despite thinking_budget=0",
                    thinking_tokens
                )

            log.info(
                "Gemini CALL: model=%s, max_tokens=%d, finish_reason=%s, usage=[%s], text_len=%d",
                resolved_model, max_tokens, finish_reason, meta_str, len(raw_text)
            )

            input_tokens, output_tokens = self._extract_token_counts(
                response, full_prompt, raw_text,
            )

            if GEMINI_RATE_LIMIT_SLEEP_SEC > 0:
                time.sleep(GEMINI_RATE_LIMIT_SLEEP_SEC)

            return LLMCallResult(
                raw_text=raw_text,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=elapsed_ms,
                model=resolved_model,
                provider="gemini",
            )

        return None

    @staticmethod
    def _is_rate_limit(exc: Exception) -> bool:
        """Detect 429 / RESOURCE_EXHAUSTED errors from the Gemini SDK."""
        msg = str(exc).lower()
        return "429" in msg or "resource_exhausted" in msg or "rate" in msg

    @staticmethod
    def _extract_token_counts(
        response: object,
        full_prompt: str,
        raw_text: str,
    ) -> tuple[int, int]:
        """Extract token counts from usage_metadata, falling back to word estimates."""
        try:
            meta = getattr(response, "usage_metadata", None)
            if meta is not None:
                inp = getattr(meta, "prompt_token_count", None)
                out = getattr(meta, "candidates_token_count", None)
                if inp is not None and out is not None:
                    return int(inp), int(out)
        except Exception:
            pass

        return len(full_prompt.split()), len(raw_text.split())
