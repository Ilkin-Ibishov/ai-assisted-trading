# CONTEXT: LLM Provider Abstraction
# Load this module when working on: agents/llm_provider/, agents/base.py,
# or any task involving LLM calls, model selection, or adding a new provider.

## Architecture Overview

The provider abstraction mirrors the broker abstraction pattern:
one ABC, one file per provider, one factory. SDK imports are isolated
so that installing only one SDK does not break the other provider.

---

## Files

```
agents/llm_provider/
├── base_llm.py       ← LLMCallResult dataclass + BaseLLMProvider ABC
├── anthropic_llm.py  ← ALL anthropic imports here ONLY
├── gemini_llm.py     ← ALL google-genai imports here ONLY
└── llm_factory.py    ← get_provider(model) with lazy imports + caching
```

## LLMCallResult (return type for all providers)
```python
@dataclass
class LLMCallResult:
    raw_text: str          # empty string on error (never raises)
    input_tokens: int
    output_tokens: int
    latency_ms: int
    model: str
    provider: str          # "anthropic" | "gemini"
```

## BaseLLMProvider (ABC)
```python
class BaseLLMProvider(ABC):
    @abstractmethod
    def call(self, system: str, user: str, model: str,
             max_tokens: int = 4096) -> LLMCallResult: ...
```
Implementations must NEVER raise. Return `LLMCallResult(raw_text="")` on error.

---

## CRITICAL IMPORT ISOLATION RULES

| File | Allowed imports |
|------|----------------|
| `anthropic_llm.py` | `anthropic` SDK |
| `gemini_llm.py` | `google.genai` SDK |
| Every other file | NEITHER — verified by grep in every audit |

- `anthropic_llm.py` uses `anthropic.Anthropic` client
- `gemini_llm.py` uses `genai.Client` from `google-genai` (new unified SDK,
  NOT the deprecated `google-generativeai` package)

---

## Factory Behavior (llm_factory.py)

```python
def get_provider(model: str) -> BaseLLMProvider:
    if model.startswith("claude-"):
        return AnthropicLLM()    # lazy import
    elif model.startswith("gemini-"):
        return GeminiLLM()       # lazy import
    else:
        raise ValueError(f"Unknown model prefix: {model}")
```

- SDK imports happen INSIDE the branch — if you only use Claude,
  google-genai is never imported
- Instances cached at module level — one client per provider type
  per process lifetime

---

## Model Selection (agents/base.py)

```python
def _get_model(self, role: str) -> str:
    cfg = load_config()
    if self._backtest_mode:
        return cfg["backtest_models"][role]   # gemini-2.5-flash
    return cfg["models"][role]                 # claude-haiku/sonnet
```

### Two independent flags
| Flag | Controls | Default | Set by |
|------|----------|---------|--------|
| `_backtest_mode` | Model selection | `False` | backtester only |
| `_use_cache` | Cache lookup/store | `False` | backtester only |

The scheduler and orchestrator NEVER set these flags.
Live trading always uses Claude with no cache.

---

## Gemini Model Map (gemini_llm.py)

```python
GEMINI_MODEL_MAP = {
    "gemini-1.5-flash": "gemini-1.5-flash",
    "gemini-1.5-pro":   "gemini-1.5-pro",
    "gemini-2.0-flash": "gemini-2.0-flash",
    "gemini-2.5-flash": "gemini-2.5-flash",
    "gemini-2.5-pro": "gemini-2.5-pro",
}
```
Unknown models are passed through with a WARNING log.

---

## Adding a New Provider

1. Create `agents/llm_provider/{name}_llm.py`
2. Implement `BaseLLMProvider.call()` — must never raise
3. Add `elif model.startswith("{prefix}-"):` branch to `llm_factory.py`
4. Add API key to `.env.example`
5. Zero other files change

---

## Known Limitation

Gemini and Claude make systematically different decisions on the same inputs.
Backtest results using Gemini do NOT predict live performance using Claude.
See context/known_limitations.md for full details.
