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

## Technical Analyst — Indicators (14 TA-Lib + 7 scalar fields = 21 keys)

Library: `talib` (lazy import inside `_compute_indicators()` only).
Minimum 30 rows required; returns all "N/A" if fewer. No pandas objects in output.

| # | Key | TA-Lib call | Return type |
|---|-----|-------------|-------------|
| 1 | `rsi` | `talib.RSI(close, 14)` | float (0-100) |
| 2 | `rsi_slope` | `rsi[-1] - rsi[-4]` | float |
| 3 | `ema9` | `talib.EMA(close, 9)` | float |
| 4 | `ema21` | `talib.EMA(close, 21)` | float |
| 5 | `ema_relation` | ema9 vs ema21 crossover | `bullish_cross` / `bearish_cross` / `above` / `below` |
| 6 | `ema_distance_pct` | `(ema9-ema21)/ema21*100` | float |
| 7 | `sma50` | `talib.SMA(close, 50)` | float |
| 8 | `sma200` | `talib.SMA(close, 200)` | float |
| 9 | `golden_cross` | `sma50 > sma200` | bool |
| 10 | `atr_pct` | `talib.ATR(h,l,c,14)/close*100` | float |
| 11 | `bb_pct` | `talib.BBANDS(close,20,2,2)` → %B | float |
| 12 | `volume_ratio` | `vol / talib.SMA(vol, 20)` | float |
| 13 | `volume_state` | derived from volume_ratio | `surge` (>2) / `high` (>1.5) / `normal` / `low` (<0.5) |
| 14 | `regime` | price vs SMA50 trend | `trend_up` / `trend_down` / `range_bound` |

Scalar fields: `close`, `prev_close`, `price_change_1d`, `price_change_5d`,
`high_20d`, `low_20d`, `data_points` (21 keys total).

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
Backtest fundamentals signals are unreliable (see context/known_limitations.md).

## Researcher Prompt — 6-Step CoT (required, in order)
1. News catalyst strength and durability
2. Technical confirmation (momentum, trend)
3. Fundamental backing (FCF, growth, valuation)
4. Market regime alignment
5. Opposing thesis rebuttal
6. Final thesis + conviction 1-10

## Market Regime (computed before trader agent)
```python
# BULL: SPY price > SMA200 AND VIX < 20
# BEAR: SPY price < SMA200 AND VIX > 30
# NEUTRAL: everything else
```
Pass regime string as context into every agent and researcher prompt.

## Token Efficiency Rules
- Never pass raw news article >500 words — summarize to ≤150 words first
- Pass computed indicator values to LLM (RSI=67.3, golden_cross=True)
  not raw OHLCV rows
- Analyst prompts use haiku — keep system prompt under 400 words
- Researcher/trader prompts use sonnet — can be richer but stay focused

## Neutral Signal Gate
If all 3 analyst signals are 0 (neutral), skip bull/bear researchers and
trader entirely — return HOLD directly. Saves ~60% of calls on low-signal days.
