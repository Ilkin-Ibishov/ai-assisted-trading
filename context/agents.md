# CONTEXT: Agents & Data Contracts
# Load this module when working on: any analyst agent, bull/bear researcher,
# trader agent, base.py, or any code that produces or consumes agent outputs.
# Also load: context/llm_providers.md if modifying LLM calls or model selection.

## Model Assignment (from config.yaml — never hardcode)

### Live / paper trading (config.models)
- Analyst agents (news, technical, fundamentals): claude-haiku-4-5-20251001
- Researchers (bull, bear) + Trader: claude-sonnet-4-6

### Backtest (config.backtest_models)
- All roles: gemini-2.5-flash

Selection controlled by `agent._backtest_mode` flag.
See context/llm_providers.md for provider factory details.

## AnalystOutput — the ONLY output contract for analyst agents
```python
@dataclass
class AnalystOutput:
    signal:     int    # MUST be -1, 0, or 1 only
    confidence: float  # MUST be 0.0 – 1.0 (clamp, never trust LLM raw value)
    summary:    str    # ≤ 3 sentences
    key_fact:   str    # single most important datapoint
    reasoning:  str    # full CoT — NEVER truncate, always store
    agent:      str    # "news" | "technical" | "fundamentals"
    ticker:     str
    trade_date: str    # YYYY-MM-DD string
    agent_call_id: int | None = None  # FK to agent_calls.id
```

## ResearcherOutput — bull and bear researchers
```python
@dataclass
class ResearcherOutput:
    side:              str    # "bull" | "bear"
    reasoning:         str    # full CoT — never truncate
    thesis:            str    # 2-3 sentences
    conviction:        int    # 1-10 integer
    key_catalyst:      str
    rebuttal:          str    # bull_rebuttal (bear) or bear_rebuttal (bull)
    suggested_hold_days: int  # 3-10
    ticker:            str
    trade_date:        str
    agent_call_id: int | None = None  # FK to agent_calls.id
```

## TraderDecision — trader agent output
```python
@dataclass
class TraderDecision:
    decision:       str    # "BUY" | "SELL" | "HOLD" — no other values
    confidence:     float  # 0.0-1.0
    primary_reason: str    # exactly 1 sentence
    hold_days:      int    # 3-10
    reasoning:      str    # full deliberation — never truncate
    ticker:         str
    trade_date:     str
    agent_call_id: int | None = None  # FK to agent_calls.id
```

## Base Agent Pattern (agents/base.py)
```python
class AnalystAgent(ABC):
    def __init__(self): ...
        # self._use_cache: bool = False      — cache lookup/store
        # self._backtest_mode: bool = False   — model selection
    def _get_model(role) -> str: ...           # reads models or backtest_models
    def _call_llm(system, user, model) -> LLMResponse: ...
        # Uses provider factory (llm_factory.get_provider)
        # Integrates cache when _use_cache=True
        # Logs to SQLite AND JSON on every call (including cache hits at cost=0)
    def _parse_json(text) -> dict: ...         # handles fenced blocks
    def _clamp_confidence(val) -> float: ...   # enforces 0.0-1.0
    def _clamp_signal(val) -> int: ...         # enforces -1/0/1
```

## Prompt Loading Pattern (all agents must follow this)
```python
from config.loader import load_prompt

prompt_text, version = load_prompt("news_analyst")  # reads config.yaml → prompts section
```

## LLM Call Logging (handled internally by _call_llm — never skip)
Every call writes to both SQLite (`agent_calls` table) and daily JSON log.
Cache hits also log at `cost_usd=0.0` with `from_cache=True` marker.

## News Analyst — Sentiment Scale
- +2: Major positive (acquisition, earnings beat >10%, legal win, new product)
- +1: Mild positive (upgrade, minor partnership, beat <10%)
-  0: Neutral or mixed
- -1: Mild negative (downgrade, minor miss)
- -2: Major negative (fraud, miss >10%, regulatory action, CEO departure)

## Technical Analyst — 21 Indicator Keys
14 TA-Lib + 7 scalar. Library: `talib` (lazy import). Min 30 rows; returns "N/A" if fewer. No pandas objects in output.
- **Trend:** rsi, rsi_slope, ema9, ema21, ema_relation, ema_distance_pct, sma50, sma200, golden_cross, regime
- **Volatility:** atr_pct, bb_pct
- **Volume:** volume_ratio, volume_state (surge/high/normal/low)
- **Price:** close, prev_close, price_change_1d, price_change_5d, high_20d, low_20d, data_points

### Baseline Signal (`_compute_baseline()`)
Deterministic Python rule-based signal passed to LLM as reference anchor:
1. Any key indicator "N/A" → HOLD
2. bullish_cross + RSI < 70 → BUY
3. bearish_cross + RSI > 30 → SELL
4. trend_down + RSI < 25 → BUY (mean-reversion)
5. Default → HOLD

The LLM may agree or disagree but must cite indicator evidence.

## Fundamentals Analyst — Ratios to Fetch
```python
info = yf.Ticker(ticker).info
# Fields: trailingPE, freeCashflow, revenueGrowth, grossMargins, debtToEquity
```
Flag earnings within 14 days → include in output as `earnings_risk: true`.

**KNOWN LIMITATION:** yfinance.info returns current ratios, not historical.
Backtest fundamentals signals are unreliable (see TECHNICAL_DEBT.md [H-02]).

## Researcher Prompt — 6-Step CoT (required, in order)
1. News catalyst strength and durability
2. Technical confirmation (momentum, trend)
3. Fundamental backing (FCF, growth, valuation)
4. Market regime alignment
5. Opposing thesis rebuttal
6. Final thesis + conviction 1-10

## Market Regime
See `context/risk_manager.md` for definition (BULL/BEAR/NEUTRAL).
Pass regime string as context into every agent and researcher prompt.

## Token Efficiency Rules
- Never pass raw news article >500 words — summarize to ≤150 words first
- Pass computed indicator values to LLM (RSI=67.3, golden_cross=True)
  not raw OHLCV rows
- Analyst prompts use haiku — keep system prompt under 400 words
- Researcher/trader prompts use sonnet — can be richer but stay focused

## Conviction Delta Gate (trader.py)
After the LLM returns a decision, the trader agent enforces:
1. **Confidence threshold**: confidence < 0.50 → HOLD
2. **Both convictions low**: bull ≤ 4 AND bear ≤ 4 → HOLD
3. **Conviction delta**: `abs(bull - bear) < min_conviction_delta` (config, default 2) → HOLD
This prevents BUY/SELL when researchers are in near-agreement (tied debates).

## Neutral Signal Gate (orchestrator.py)
If all 3 analyst signals are 0 (neutral) and `pipeline.neutral_signal_gate: true`
in config, skip bull/bear researchers and trader entirely — return HOLD directly.
Saves ~60% of LLM calls on low-signal days. Gate can be disabled in config.

## Fundamentals Price Context (fundamentals_analyst.py)
The fundamentals analyst enriches its prompt with day-varying price metrics:
- 5-day and 20-day price change %
- Distance from 52-week high/low %
- ATR14 as % of price
All data strictly before `trade_date` (no lookahead). Fetched fundamentals
(yfinance ratios) are cached per-ticker at `{DATA_DIR}/fundamentals/{ticker}.json`
(default `data/fundamentals/`; overridden by `DATA_DIR` env var).
