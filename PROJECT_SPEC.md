# PROJECT_SPEC.md — AI-Assisted Trading System

> **Last updated:** Step 17 complete (Technical Analyst upgrade)
> **Test suite:** 147 tests passing
> **Status:** Active development — backtest phase

> This file serves as the architectural reference: what the system SHOULD be.
> See WALKTHROUGH.md for what HAS been built and how.
> See CURRENT_TASK.md for what to build RIGHT NOW.

---

## Section 1 — System Overview

An AI-assisted stock trading system that uses LLM agents (Claude for live
trading, Gemini for backtesting) to analyse market data, generate trading
signals, and execute trades through a broker-agnostic execution layer.
The system prioritises safety (kill switch, stop-losses, human approval)
over speed, and auditability (every LLM call logged) over convenience.

---

## Section 2 — Key Decisions

| Decision | Value | Rationale |
|----------|-------|-----------|
| Paper broker | Alpaca | Free paper trading API, well-documented Python SDK |
| Live broker | Interactive Brokers (IBKR) | Alpaca does not support live trading from Azerbaijan; IBKR does |
| User residence | Azerbaijan | Constrains broker choice for live trading |
| Universe | 20 large-cap US equities | AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA, JPM, V, UNH, XOM, LLY, JNJ, WMT, MA, PG, HD, MRK, AVGO, CVX |
| Analyst model | claude-haiku-4-5-20251001 | Fast + cheap for high-volume per-ticker analysis |
| Researcher/Trader model | claude-sonnet-4-6 | Stronger reasoning for synthesis and decisions |
| LLM (backtesting) | Gemini 2.5 Flash | Free via Google AI, avoids ~$500 backtest cost |
| LLM abstraction | Provider factory | Claude for live, Gemini for backtest, config-driven |
| Database | SQLite (WAL mode) | Single-user, no deployment overhead, sufficient for daily trading |
| Frontend | Single HTML file (Tailwind + Chart.js via CDN) | No build step, no node_modules, instant deployment |
| Config | YAML (config/config.yaml) | Human-readable, version-controllable, `@lru_cache` loaded once |
| Broker abstraction | execution/base_broker.py ABC | Swap Alpaca → IBKR by changing one config line + implementing one file |
| Indicators | TA-Lib (14 total) | Upgraded from 4 manual pandas calcs |
| Baseline signal | Python rule-based | EMA cross + RSI anchor for trader agent |
| Historical news | Limited — Alpaca | Free tier: 2 years max. Backtest news signals unreliable |
| Fundamentals data | Point-in-time only | yfinance.info returns today's ratios, not historical — backtest fundamentals unreliable |

---

## Section 3 — Agent Pipeline Architecture

```
Data Pipeline                    Agent Chain                          Execution
─────────────                    ───────────                          ─────────
fetch_ohlcv()   ──┐
fetch_news()    ──┤     ┌──────────────────────┐
get_snapshot()  ──┘     │  3 Analysts (haiku)   │
                   ├───▶│  news · tech · fund   │
                   │    └──────────┬───────────┘
                   │               │ AnalystOutput ×3
                   │    ┌──────────▼───────────┐
                   │    │  2 Researchers (sonnet)│
                   │    │  bull · bear          │
                   │    └──────────┬───────────┘
                   │               │ ResearcherOutput ×2
                   │    ┌──────────▼───────────┐
                   │    │  1 Trader (sonnet)    │
                   │    └──────────┬───────────┘
                   │               │ TraderDecision
                   │    ┌──────────▼───────────┐
                   │    │  Risk Manager (Python)│     ┌──────────────┐
                   │    │  sizing · approval    │────▶│  Executor    │
                   │    └──────────────────────┘     │  broker call │
                   │                                  └──────────────┘
```

---

## Section 4 — Inter-Agent Data Contracts

These are the ONLY allowed interfaces between agents:

```python
@dataclass
class AnalystOutput:
    signal: int          # -1 (bearish) | 0 (neutral) | 1 (bullish)
    confidence: float    # 0.0 - 1.0, always clamped
    summary: str         # ≤ 3 sentences
    key_fact: str
    reasoning: str       # full CoT, never truncated
    agent: str           # "news" | "technical" | "fundamentals"
    ticker: str
    trade_date: str      # YYYY-MM-DD

@dataclass
class ResearcherOutput:
    side: str            # "bull" | "bear"
    reasoning: str       # never truncate
    thesis: str          # 2-3 sentences
    conviction: int      # 1-10
    key_catalyst: str
    rebuttal: str
    suggested_hold_days: int  # 3-10
    ticker: str
    trade_date: str

@dataclass
class TraderDecision:
    decision: str        # "BUY" | "SELL" | "HOLD"
    confidence: float    # 0.0 - 1.0
    primary_reason: str  # exactly 1 sentence
    hold_days: int       # 3-10
    reasoning: str       # never truncate
    ticker: str
    trade_date: str
```

Never invent field names beyond these.

---

## Section 5 — Risk Rules

All values loaded from `config/config.yaml` — never hardcoded in code.

| Rule | Config key | Value | Enforcement |
|------|-----------|-------|-------------|
| Max position size | `risk.max_position_pct` | 5% of portfolio | `evaluate_trade()` |
| Max portfolio exposure | `risk.max_portfolio_exposure` | 30% total invested | `evaluate_trade()` |
| Stop-loss | `risk.stop_loss_pct` | 4% from entry | `check_stop_losses()` every 5 min |
| Kill switch drawdown | `risk.kill_switch_drawdown` | 15% from peak | `check_kill_switch()` |
| Earnings proximity window | `risk.earnings_proximity_days` | 14 days | `calculate_shares()` |
| Earnings size reduction | `risk.earnings_size_reduction` | 50% of normal | `calculate_shares()` |
| Min conviction to trade | `risk.min_conviction_to_trade` | 5 (of 10) | `evaluate_trade()` |

### Conviction-based position sizing

| Conviction | Config key | Portfolio % |
|------------|-----------|-------------|
| >= 8 (high) | `conviction_sizing.high_pct` | 4% |
| >= 6 (medium) | `conviction_sizing.medium_pct` | 2% |
| < 6 (low) | `conviction_sizing.low_pct` | 1% |

### Kill switch behaviour
- Activates when portfolio drawdown reaches -15% from peak
- Halts ALL trading immediately — no new orders placed
- Can ONLY be reset manually via `reset_kill_switch(confirmed=True)`
- Never resets automatically

### Stop-loss behaviour
- Long positions: triggers when current price <= stop_price
- Short positions: triggers when current price >= stop_price
- Checked every 5 minutes during market hours
- Triggers immediate exit order

---

## Section 6 — Model Assignment

### Live / paper trading models (from `config.models`)

| Role | Model | Notes |
|------|-------|-------|
| Analyst agents | `claude-haiku-4-5-20251001` | Fast + cheap for per-ticker analysis |
| Researchers | `claude-sonnet-4-6` | Stronger reasoning for synthesis |
| Trader | `claude-sonnet-4-6` | Final decision-making |

### Backtest models (from `config.backtest_models`)

| Role | Model | Notes |
|------|-------|-------|
| Analyst agents | `gemini-2.5-flash` | Free via Google AI |
| Researchers | `gemini-2.5-flash` | Free via Google AI |
| Trader | `gemini-2.5-flash` | Free via Google AI |

### Model selection mechanism

Model selection is controlled by `agent._backtest_mode` flag:
- When `_backtest_mode=True`, agents use `config.backtest_models`
- When `_backtest_mode=False` (default), agents use `config.models`
- Cache (`_use_cache`) is independent of model selection

The `_get_model(role)` method on `AnalystAgent` reads the appropriate
config section based on the flag.

> **KNOWN LIMITATION:** Gemini and Claude make systematically different
> decisions. Backtest results using Gemini do not directly predict live
> performance using Claude. This is an accepted tradeoff for cost viability
> during validation.

---

## Section 7 — LLM Provider Abstraction

### Files

```
agents/llm_provider/
├── base_llm.py       ← LLMCallResult dataclass + BaseLLMProvider ABC
├── anthropic_llm.py  ← ALL anthropic imports here ONLY
├── gemini_llm.py     ← ALL google-genai imports here ONLY
└── llm_factory.py    ← get_provider(model) with lazy imports
```

### Critical rules

- **No file outside `anthropic_llm.py` may import `anthropic`.**
- **No file outside `gemini_llm.py` may import `google-genai`.**
- Verified by grep in every audit.

### Factory behavior (`get_provider`)

```
model.startswith("claude-")  → AnthropicLLM()
model.startswith("gemini-")  → GeminiLLM()
else                         → ValueError
```

Instances are cached at module level — one client per provider type per
process lifetime.

### Adding a new provider

1. Create `agents/llm_provider/{name}_llm.py`
2. Implement `BaseLLMProvider` (the `call()` method)
3. Add a branch to `llm_factory.py`
4. Zero other files change

### SDK note

Gemini provider uses `google-genai` (the new unified Google GenAI SDK),
not the deprecated `google-generativeai` package.

---

## Section 8 — LLM Response Cache

### Purpose

Makes backtesting economically viable. Without cache, a 2-year backtest
costs ~$500. With cache, first run ~$15 for 3 months. Subsequent runs on
the same date range cost $0.

### Cache table

`llm_response_cache` in SQLite (11th table in `db/schema.sql`).

### Cache key

SHA-256 hash of the composite string:

```
{agent}|{prompt_version}|{prompt_content_hash}|{ticker}|{trade_date}|{sha256(user_prompt[:500])}
```

**Prompt content hash:** SHA-256 of actual prompt file contents. If a prompt
file is edited without a version bump, the cache auto-invalidates. If the
file is missing, falls back to the version string with a WARNING log.

### Two independent flags on AnalystAgent

| Flag | Controls | Default |
|------|----------|---------|
| `_use_cache: bool` | Cache lookup/store | `False` |
| `_backtest_mode: bool` | Model selection (Gemini vs Claude) | `False` |

The backtester sets both to `True`. The scheduler and orchestrator never
set either — live trading always uses fresh Claude calls.

### Cost estimates

| Scenario | Cost |
|----------|------|
| Per ticker per day | ~$0.048 (3 haiku + 3 sonnet calls) |
| Full validate split (520 days, 20 tickers) | ~$499 uncached |
| Phased approach (5 tickers, 3 months) | ~$15 first run |

### Neutral signal gate

If all 3 analyst signals are 0 (neutral), the pipeline skips bull/bear
researchers and trader entirely — returns HOLD directly. Saves ~60% of
LLM calls on low-signal days.

---

## Section 9 — Technical Indicators

### Library

TA-Lib (`talib`). Lazy import inside `_compute_indicators()` method only —
never at module level. Tests must pass even without TA-Lib installed.

### Data requirements

Minimum 30 rows of OHLCV data before any computation. All indicators return
`"N/A"` (string) on insufficient data or NaN. All indicators return Python
scalars only — never pandas objects.

### Indicator table (14 indicators)

| Key | Formula | Interpretation |
|-----|---------|----------------|
| `rsi` | RSI(close, 14) | 0-100; >70 overbought, <30 oversold |
| `rsi_slope` | RSI today - RSI 3 days ago | Positive = momentum building, negative = fading |
| `ema9` | EMA(close, 9) | Short-term trend |
| `ema21` | EMA(close, 21) | Medium-term trend |
| `ema_relation` | EMA9 vs EMA21 crossover state | `bullish_cross`, `bearish_cross`, `above`, `below` |
| `ema_distance_pct` | (EMA9 - EMA21) / EMA21 × 100 | Trend strength; >2% = strong, <-2% = strong bearish |
| `sma50` | SMA(close, 50) | Intermediate trend |
| `sma200` | SMA(close, 200) | Long-term trend |
| `golden_cross` | SMA50 > SMA200 | `True` = bullish structure, `False` = bearish |
| `atr_pct` | ATR(14) / close × 100 | Volatility as % of price; >3% = high vol |
| `bb_pct` | (close - BB_lower) / (BB_upper - BB_lower) | 0-1 range; >1 = above upper band, <0 = below lower |
| `volume_ratio` | today_vol / SMA(vol, 20) | >1.5 = high interest, <0.5 = low interest |
| `volume_state` | Categorical from volume_ratio | `surge` (>2), `high` (>1.5), `normal`, `low` (<0.5) |
| `regime` | Price vs SMA50 trend | `trend_up`, `trend_down`, `range_bound` |

### Scalar fields (also returned by `_compute_indicators`)

| Key | Value |
|-----|-------|
| `close` | Latest closing price |
| `prev_close` | Previous day's close |
| `price_change_1d` | 1-day price change % |
| `price_change_5d` | 5-day price change % |
| `high_20d` | 20-day high |
| `low_20d` | 20-day low |
| `data_points` | Number of rows in input DataFrame |

### Baseline signal

`_compute_baseline(indicators) -> "BUY" | "SELL" | "HOLD"`

Rules applied in priority order:

1. Any key indicator is `"N/A"` → **HOLD**
2. `ema_relation == "bullish_cross"` AND `rsi < 70` → **BUY**
3. `ema_relation == "bearish_cross"` AND `rsi > 30` → **SELL**
4. `regime == "trend_down"` AND `rsi < 25` → **BUY** (mean reversion)
5. Default → **HOLD**

The baseline is passed to the LLM as a reference anchor. The LLM may agree
or disagree but must cite evidence from the indicators.

---

## Section 10 — Broker Abstraction

```
execution/
├── base_broker.py      ← OrderResult + BaseBroker ABC (interface only)
├── alpaca_broker.py    ← ALL alpaca-py imports (paper trading)
├── ibkr_broker.py      ← Stub — implement for live trading (Step 26)
├── broker_factory.py   ← get_broker() reads config, lazy imports
└── executor.py         ← Safety checks + pending trade lifecycle
```

**Critical rule:** No file outside `execution/alpaca_broker.py` may import alpaca-py.

**To switch brokers:**
1. Add credentials to `.env`
2. Set `execution.broker` in `config.yaml`
3. Implement the broker file
4. Zero changes anywhere else

---

## Section 11 — Execution Layer

### Pending trade lifecycle
```
submit_for_approval()  →  status: pending  →  dashboard approve/reject
                                           →  auto-expire after 30 min
approve  →  execute_approved_trade()  →  5 safety checks  →  broker.place_market_order()
```

### 5 safety checks (execute in order, abort on first failure)
1. Trade exists and is in 'approved' state
2. Trade has not expired (expires_at > now)
3. Kill switch is not active (DB check)
4. Market is open (broker.is_market_open())
5. No duplicate position in same direction (broker.get_open_positions())

---

## Section 12 — Database Schema

11 tables in `db/schema.sql`:

| Table | Purpose | Added in |
|-------|---------|----------|
| `agent_calls` | Every LLM API call (tokens, latency, cost, raw I/O) | Step 2 |
| `agent_signals` | Parsed AnalystOutput per ticker per day | Step 2 |
| `researcher_outputs` | Bull/bear researcher theses | Step 2 |
| `trader_decisions` | Final BUY/SELL/HOLD decisions | Step 2 |
| `trades` | Every order placed and closed, with PnL | Step 2 |
| `positions` | Currently open positions | Step 2 |
| `portfolio_snapshots` | End-of-day portfolio state | Step 2 |
| `prompt_versions` | Registry of all prompt file versions | Step 2 |
| `system_health` | Daily health check results | Step 2 |
| `pending_trades` | Trades awaiting dashboard approval | Step 15a |
| `llm_response_cache` | Cached LLM responses for backtest replay | Step 16.5 |

---

## Section 13 — Config Structure

`config/config.yaml` — 14 top-level sections:

| Section | Key parameters |
|---------|---------------|
| `universe` | 20 tickers |
| `models` | analyst → haiku, researcher/trader → sonnet |
| `backtest_models` | analyst/researcher/trader → gemini-2.5-flash |
| `prompts` | Version strings for all 6 agent prompts |
| `risk` | stop_loss 4%, kill_switch 15%, max_position 5% |
| `conviction_sizing` | High/medium/low position sizing thresholds |
| `data` | 10 articles/ticker, 5/20-day OHLCV windows |
| `backtest` | Train 2018-2021, validate 2022-2023, test 2024 |
| `performance_targets` | Sharpe >= 1.0, max_drawdown -15%, win_rate >= 52% |
| `scheduler` | 09:20 ET run time, 09:15 ET health check |
| `dashboard` | localhost:8000, auto_trade=false |
| `alerts` | $5/day API cost cap, low win rate threshold |
| `execution` | broker=alpaca, paper=true, approval_window=30min |
| `logging` | db_path, log_dir, level |

---

## Section 14 — Prompt Management

- All prompts live in `prompts/` as versioned `.txt` files
- Loaded via `config/loader.py → load_prompt(agent_key)`
- Version string from `config.yaml → prompts.{agent_key}`
- Never hardcode prompt text in agent `.py` files
- Haiku prompts: system prompt under 400 words
- Sonnet prompts: richer but focused

| Prompt file | Agent | Model |
|-------------|-------|-------|
| `news_analyst_v1.txt` | NewsAnalyst | haiku |
| `technical_analyst_v1.txt` | TechnicalAnalyst (v1, retired) | haiku |
| `technical_analyst_v2.txt` | TechnicalAnalyst (current) | haiku |
| `fundamentals_analyst_v1.txt` | FundamentalsAnalyst | haiku |
| `bull_researcher_v1.txt` | BullResearcher | sonnet |
| `bear_researcher_v1.txt` | BearResearcher | sonnet |
| `trader_v1.txt` | Trader | sonnet |

---

## Section 15 — Data Pipeline

### Lookahead safety (critical invariant)
- OHLCV: `df[df.index < trade_date]` — strict less-than
- News: only articles from midnight ET to 09:30 ET on trade_date
- Fallback: if fewer than 2 news articles, window extends 48 hours back

### Caching
- OHLCV: `data/ohlcv/{ticker}.parquet` (pyarrow engine)
- News: `data/news/{ticker}/{YYYY-MM-DD}.json`

### Market regime
- BULL: SPY > SMA200 AND VIX < 20
- BEAR: SPY < SMA200 AND VIX > 20
- NEUTRAL: everything else (or insufficient data)

---

## Section 16 — Backtesting

| Split | Start | End |
|-------|-------|-----|
| Train | 2018-01-01 | 2021-12-31 |
| Validate | 2022-01-01 | 2023-12-31 |
| Test | 2024-01-01 | 2024-12-31 |

**Performance targets:**
- Sharpe ratio >= 1.0
- Max drawdown >= -15%
- Win rate >= 52%

Commission: 0.5% per trade (open and close).

---

## Section 17 — Logging Architecture

### Two parallel systems — always write both

1. **SQLite (`db/trading.db`)** — structured, queryable
   - Every LLM call: agent, model, prompt_version, tokens, latency, cost
   - Raw prompt + raw response stored in `agent_calls` table
   - Parsed outputs in `agent_signals`, `researcher_outputs`, `trader_decisions`
   - Trade lifecycle in `trades` + `positions`
   - Portfolio snapshots for equity curve tracking

2. **JSON files (`logs/YYYY-MM-DD.json`)** — forensic, immutable, never deleted
   - Append-only, one entry per LLM call
   - Contains: ts, agent, model, prompt_version, ticker, trade_date,
     latency_ms, input_tokens, output_tokens, cost_usd, raw_prompt, raw_response

### Cost estimation
```python
COST_PER_1K_INPUT  = { "haiku": $0.00025, "sonnet": $0.003 }
COST_PER_1K_OUTPUT = { "haiku": $0.00125, "sonnet": $0.015 }
```
Daily cost cap: $5.00 (configurable via `alerts.max_daily_api_cost_usd`).

---

## Section 24 — Known Limitations & Technical Debt

### HIGH — Survivorship Bias

Universe of 20 stocks selected as of today. Stocks that were in the S&P 500
during the backtest period but later dropped are excluded. Backtest results
are inflated.

**Fix:** Use point-in-time S&P 500 membership data.
**Required before:** treating backtest as ground truth.

### HIGH — Fundamentals Lookahead Bias

`yfinance.info` returns current P/E, FCF, revenue growth — not historical
values. Backtesting 2022 with 2026 data is future knowledge. Fundamentals
agent backtest results are unreliable.

**Fix:** Rebuild fundamentals agent using SEC EDGAR historical filings.
**Required before:** trusting fundamentals signals in backtest.

### HIGH — Model Inconsistency (Gemini backtest vs Claude live)

Gemini and Claude make systematically different decisions. Backtest
performance with Gemini does not predict live performance with Claude.

**Mitigation:** Technical-only backtest (disable news + fundamentals) gives
cleaner signal. Paper trading forward gives true Claude performance data.
**Required before:** using backtest to set live parameters.

### MEDIUM — NYSE Holidays Not Handled

Backtester uses `pd.bdate_range` (business days) but does not exclude NYSE
holidays (Christmas, Thanksgiving, MLK Day, etc). Scheduler may attempt to
run on these days.

**Fix:** Integrate `pandas_market_calendars` or `exchange_calendars`.
**Required before:** unattended live scheduler operation.

### MEDIUM — API Cost vs Portfolio Size

Live Claude calls for 20 tickers cost ~$0.96/day = ~$20/month. On a $200
portfolio this is 10% monthly drag before any trades. Not economically
viable at this capital level.

**Mitigation:** Reduce to 10 tickers (~$0.48/day). Add neutral signal gate
to skip expensive researcher/trader calls.
**Required before:** claiming the system is profitable.

### MEDIUM — Correlated Drawdowns

30% max exposure rule assumes stocks move independently. In a market crash,
all 20 stocks fall simultaneously. Real portfolio risk may be higher than
rules suggest.

**Fix:** Add sector concentration limit (max 3 tickers from same sector held
simultaneously).
**Required before:** live trading at meaningful capital.

### MEDIUM — Historical News Coverage

Alpaca News API free tier covers only 2 years back. News signals cannot be
backtested beyond this window.

**Fix:** Paid Alpaca plan, or alternative (Benzinga, Tiingo).
**Current workaround:** disable news agent in backtest.

### LOW — Gemini FutureWarning

google-genai SDK emits Python 3.17 deprecation warnings from internal
dependencies. Not actionable on our side. Monitor for SDK updates.

### LOW — SQLite Concurrency

SQLite does not support concurrent writes. If scheduler and dashboard both
write simultaneously, writes may queue. Acceptable for single-user local
deployment. Not acceptable for multi-user or cloud deployment.

**Fix:** Migrate to PostgreSQL for production.

### LOW — Gemini Model Deprecation Risk

Google deprecates Gemini model versions without long notice periods.
`gemini-2.0-flash` was deprecated and returns 404 for new API keys as of
early 2026. `gemini-2.5-flash` is the current successor.

**Mitigation:** Model strings live in `config.yaml` only — never hardcoded.
Updating to a new Gemini model requires changing one config value.
**Monitor:** https://ai.google.dev/gemini-api/docs/models
**Action required:** Check model availability before each new project phase.

---

## Section 25 — Directory Structure (current)

```
ai-assisted-trading/
├── .cursor/rules/           ← Tier 1: automatic AI guardrails (7 rules)
├── context/                 ← Tier 2: on-demand deep reference (9 modules)
│   └── tests/               ← Test specifications (9 spec files)
├── agents/                  ← LLM-powered agent modules
│   ├── base.py              ← AnalystAgent ABC + data contracts
│   ├── news_analyst.py
│   ├── technical_analyst.py ← 14 TA-Lib indicators + baseline signal
│   ├── fundamentals_analyst.py
│   ├── bull_researcher.py
│   ├── bear_researcher.py
│   ├── trader.py
│   └── llm_provider/        ← LLM provider abstraction
│       ├── base_llm.py      ← LLMCallResult + BaseLLMProvider ABC
│       ├── anthropic_llm.py ← Anthropic Claude (sole anthropic SDK owner)
│       ├── gemini_llm.py    ← Google Gemini (sole google-genai SDK owner)
│       └── llm_factory.py   ← get_provider() with lazy imports + caching
├── backtest/                ← Historical backtesting
│   └── backtester.py
├── config/                  ← Centralised configuration
│   ├── config.yaml          ← 14 top-level sections
│   └── loader.py
├── db/                      ← SQLite persistence
│   ├── schema.sql           ← 11 tables
│   └── db.py                ← 21 public functions
├── dashboard/               ← Web dashboard
│   ├── main.py              ← FastAPI backend (10 routes)
│   └── static/
│       └── index.html       ← Single-file frontend (Tailwind + Chart.js)
├── execution/               ← Broker abstraction + trade execution
│   ├── base_broker.py       ← OrderResult + BaseBroker ABC
│   ├── alpaca_broker.py     ← Alpaca implementation (sole alpaca-py owner)
│   ├── ibkr_broker.py       ← IBKR stub (NotImplementedError)
│   ├── broker_factory.py    ← get_broker() factory
│   └── executor.py          ← Safety checks + pending trade lifecycle
├── pipeline/                ← Data ingestion + orchestration
│   ├── pipeline.py          ← OHLCV + news with caching
│   └── orchestrator.py      ← Daily pipeline wiring all agents
├── prompts/                 ← LLM prompt files (versioned, 7 files)
├── risk/                    ← Pure Python risk management
│   └── risk_manager.py
├── scheduler/               ← Scheduled jobs
│   └── scheduler.py         ← Health checks + morning run + stop-loss monitor
├── tests/                   ← pytest suite (147 tests)
│   ├── conftest.py
│   ├── fixtures/
│   ├── test_db.py
│   ├── test_config.py
│   ├── test_pipeline.py
│   ├── test_analysts.py
│   ├── test_researchers.py
│   ├── test_trader.py
│   ├── test_risk_manager.py
│   ├── test_orchestrator.py
│   ├── test_backtester.py
│   ├── test_execution.py
│   ├── test_llm_cache.py
│   └── test_llm_provider.py
├── utils/                   ← Shared utilities
│   ├── json_logger.py
│   └── llm_cache.py         ← Cache key computation + cost estimator
├── data/ohlcv/              ← Cached market data (parquet)
├── logs/                    ← Daily JSON audit logs
├── CURRENT_TASK.md          ← Session manifest
├── WALKTHROUGH.md           ← Build history log
├── PROJECT_SPEC.md          ← This file — architectural reference
└── requirements.txt
```

---

## Section 26 — Build Order Checklist

| Step | Task | Status | Tests |
|------|------|--------|-------|
| 1 | Project scaffolding + Cursor rules | ✅ Done | — |
| 2 | SQLite schema + db.py | ✅ Done | — |
| 3 | Config loader | ✅ Done | — |
| 4 | Base agent + JSON logger | ✅ Done | — |
| 5 | Data pipeline | ✅ Done | — |
| 6 | News Analyst agent | ✅ Done | — |
| 7 | Technical Analyst agent (v1, 4 indicators) | ✅ Done | — |
| 8 | Fundamentals Analyst agent | ✅ Done | — |
| 9 | Bull Researcher agent | ✅ Done | — |
| 10 | Bear Researcher agent | ✅ Done | — |
| 10.5 | Unit test suite | ✅ Done | 55 passed |
| 11 | Trader agent | ✅ Done | 55 passed |
| 12 | Risk manager | ✅ Done | 55 passed |
| 13 | Orchestration pipeline | ✅ Done | 55 passed |
| 14 | Backtester | ✅ Done | 55 passed |
| 14.5 | Test gap fill (Steps 11-14) | ✅ Done | 98 passed |
| 15a | Execution layer + broker abstraction | ✅ Done | 114 passed |
| 15b | FastAPI dashboard backend | ✅ Done | 118 passed |
| 15c | Dashboard frontend (single HTML file) | ✅ Done | 118 passed |
| 16 | Scheduler + health checks | ✅ Done | 118 passed |
| 16.5 | LLM response cache + backtester CLI | ✅ Done | 124 passed |
| 16.6 | LLM provider abstraction (Claude + Gemini) | ✅ Done | 135 passed |
| 17 | Technical Analyst upgrade (14 indicators, TA-Lib) | ✅ Done | 147 passed |
| 18 | Ground truth evaluation layer | ✅ Done | 234 passed |
| 19 | Baseline signal integration | ✅ Done | 234 passed |
| 20 | NYSE holiday calendar | ⬜ Pending | — |
| 21 | Sector concentration limit | ⬜ Pending | — |
| 22 | Phase 1 backtest (5 tickers, 3 months, Gemini) | ⬜ Pending | — |
| 23 | Prompt A/B framework (v1 vs v2 comparison) | ⬜ Pending | — |
| 24 | Signal quality & calibration analysis | ⬜ Pending | — |
| 25 | Paper → live transition checklist verification | ⬜ Pending | — |
| 26 | IBKR broker implementation (ibkr_broker.py) | ⬜ Pending | — |
| 27 | Fundamentals agent rebuild (SEC EDGAR historical) | ⬜ Pending | — |
| 28 | Survivorship bias fix (point-in-time universe) | ⬜ Pending | — |

---

## Section 27 — Engineering Rules

These rules are enforced via `.cursor/rules/*.mdc` and must never be violated.

### Absolute invariants
1. **No lookahead** — OHLCV data uses `df[df.index < trade_date]` (strict less-than). News uses only pre-market window. The trade_date row is never included in agent inputs.
2. **Full audit trail** — Every LLM call logs to both SQLite AND daily JSON. Raw prompt and raw response are stored. Nothing is summarised or truncated in the log.
3. **LLM never controls risk** — `risk/risk_manager.py` is pure Python. Zero LLM calls. All risk decisions are deterministic hard rules from config.yaml. If you find yourself writing an LLM call in risk_manager.py, stop immediately.
4. **Config over code** — Model strings, risk thresholds, ticker lists, prompt versions, sizing parameters: all come from `config/config.yaml`. Never hardcode.
5. **Prompts in files** — Prompt text lives in `prompts/*.txt`, loaded via `load_prompt()`. Never hardcode prompt text in agent `.py` files.
6. **Broker isolation** — alpaca-py imports are allowed ONLY in `execution/alpaca_broker.py`. No other file in the project may import alpaca-py directly.
7. **Fail loudly at startup** — Missing config, missing API keys, missing schema: raise immediately. Never proceed with defaults for critical infrastructure.
8. **Fail safely at runtime** — Every db.py function wraps in try/except. Every broker method returns a sentinel on failure. Agent failures for one ticker don't abort the pipeline.
9. **Signals are -1, 0, 1 only** — No other values. Enforced by `_clamp_signal()`.
10. **Confidence is 0.0-1.0 only** — Enforced by `_clamp_confidence()`. Never trust raw LLM output.
11. **Kill switch requires manual reset** — `reset_kill_switch(confirmed=True)` is the only way. Never resets automatically.
12. **Test suite must pass** — Run `pytest tests/ -v --tb=short` after every session. Fix the implementation, not the test. Never skip/xfail a failing test.
13. **LLM provider isolation** — `anthropic` imports only in `anthropic_llm.py`, `google-genai` imports only in `gemini_llm.py`. Verified by grep in every audit.
14. **Cache never used in live trading** — `_use_cache` and `_backtest_mode` default to `False`. Only the backtester sets them to `True`. Scheduler and orchestrator never reference them.
15. **TA-Lib lazy import** — `import talib` inside the method, not at module level. Tests must pass even without TA-Lib installed (tests mock the computation).
16. **Backtest results require caveats** — Any backtest metric reported must note: survivorship bias present, fundamentals data unreliable, Gemini ≠ Claude. Never report backtest Sharpe as if it were live performance.

### Python standards
- Python 3.11+ syntax (union types `X | Y`, match statements, zoneinfo)
- Type hints on every function signature
- Docstrings for every class and public function
- `pathlib.Path` for all file paths
- `logging` module, never `print()`
- Specific exception types, never bare `except:`
- No global mutable state

---

## Section 28 — CURRENT_TASK.md Template

Every `CURRENT_TASK.md` session manifest must include:

- **Task:** What to build in this session
- **Context modules:** Which `context/*.md` files to load
- **Relevant existing files:** Files that may be read or modified
- **Expected output files:** Files that will be created
- **Definition of done:** How to verify the task is complete
- **Constraints:** Boundaries and restrictions
- **Notes:** Supplementary information

### Additional requirements (added Step 17+)

For any agent or indicator session, CURRENT_TASK.md must also specify:

- **TA-Lib requirement:** Whether TA-Lib is required and which install
  method (`pip install TA-Lib` on Linux/Mac, `pip install TA-Lib-binary`
  on Windows)
- **Backtest flag impact:** Whether `_backtest_mode` or `_use_cache` are
  affected by the changes
- **Prompt version:** Which prompt version is being created or updated
  (e.g., `technical_analyst_v2`)
