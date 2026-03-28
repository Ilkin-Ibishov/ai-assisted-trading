# TIINGO NEWS API INTEGRATION — PHASE 1: CRITICAL ANALYSIS ONLY

## Your Role
You are a **senior code auditor**. You have been given an implementation plan for integrating Tiingo News API into this trading system. Your job is to **read the codebase, critically evaluate the plan, identify problems, and produce a detailed report.**

**RULES:**
1. **DO NOT write any code or modify any files.** This is analysis only.
2. **Read every file listed in the "Files to Read" section before forming opinions.**
3. **Challenge every assumption in the plan.** The plan was written by someone who cannot see the code — the actual code structure may differ.
4. **If the plan is wrong about how something works, say so explicitly** with file:line references.
5. **If you discover a better approach, propose it** with justification.
6. **If you find risks the plan doesn't mention, flag them.**

---

## The Problem Being Solved

The news analyst produces zero-value output (258/258 HOLD at 0.00 confidence) because there is no historical news data for 2022. The system currently uses yfinance for news, which only returns recent articles. This means:
- 1/3 of the analyst layer is non-functional for backtests
- Bull/bear debate runs on 2 inputs instead of 3
- Conviction deltas are compressed to 0-1, blocking most trades via the conviction gate
- The system cannot be properly evaluated until all 3 analysts contribute real signals

## The Proposed Solution

Replace yfinance news fetching with Tiingo News API:
- REST endpoint: `GET https://api.tiingo.com/tiingo/news?tickers=AAPL&startDate=...&endDate=...&limit=10&token=KEY`
- Free tier: 1,000 requests/hour, historical back to ~2014
- Returns: JSON array with `title`, `description`, `source`, `publishedDate`, `tickers`, `url`
- Use for BOTH historical backtesting and future live trading (unified provider)
- Cache articles to `data/news/{ticker}/{YYYY-MM-DD}.json` (fetch once, cache forever)

## The Proposed Implementation Plan

### 1. Config changes
- `config/config.yaml` → add `data.news_provider: "tiingo"`, `data.tiingo_lookback_hours: 48`, `data.tiingo_max_articles: 10`
- `.env.example` → add `TIINGO_API_KEY=`

### 2. New fetch function
- Add `_fetch_tiingo_news(ticker, trade_date, lookback_hours, max_articles)` to `pipeline/pipeline.py`
- Compute time window: `trade_date 09:30 ET - lookback_hours` to `trade_date 09:30 ET` (lookahead safe)
- Map Tiingo fields to internal schema: `title→headline`, `description→summary`, `source→source`, `publishedDate→published_at`
- Wrap in try/except, return `[]` on failure

### 3. Provider dispatch
- In the existing news fetch path, dispatch based on `config.data.news_provider`
- Tiingo → call new function; yfinance → call existing function

### 4. Cache integration
- Use existing `data/news/{ticker}/{YYYY-MM-DD}.json` cache
- Check cache before fetching; write after fetching

### 5. Rate limiting
- Add 0.1s delay between Tiingo API calls (stays under 1000/hr limit)

### 6. Article word limit
- Enforce 500-word max per CLAUDE.md rules (truncate to 150 words if over)

### 7. Tests
- Mock API responses, verify format matches internal schema
- Test time window params (lookahead safety)
- Test API error handling → returns empty list
- Test missing API key → returns empty list
- Test cache write/read
- Test provider dispatch

---

## YOUR ANALYSIS TASKS

### Task A — Verify the existing news data path
1. Read `pipeline/pipeline.py` end to end. Find `_fetch_yfinance_news()` or equivalent.
2. Trace the FULL path: where is it called? What does it return? What format? What fields?
3. How does the JSON cache at `data/news/` work? Is it per-ticker-per-date? Does the cache check happen before or after the fetch? Who writes it?
4. How do articles get passed to the news analyst? What format does `agents/news_analyst.py` expect?
5. Document the exact internal article schema (field names, types) that the news analyst consumes.

### Task B — Evaluate the plan against reality
For each of the 7 steps in the plan:
1. Is the proposed file location correct? (e.g., is `pipeline/pipeline.py` actually where news fetching lives, or is it somewhere else?)
2. Is the proposed field mapping correct? Does `title→headline` match what the news analyst actually expects?
3. Is the cache logic description accurate? Does the plan's cache approach match the existing pattern or conflict with it?
4. Are there hidden dependencies the plan missed? (e.g., does the orchestrator do something special with news data before passing it to the analyst?)

### Task C — Identify risks and gaps
1. **Tiingo article content:** The plan uses `description` field. But Tiingo's `description` is typically 1-3 sentences — much shorter than a full article. Is this enough for the news analyst to produce meaningful signals? Or does Tiingo have a `content` or full-text field?
2. **Timezone handling:** The plan converts to ET for the time window. Is this consistent with how the rest of the system handles timezones? Does the existing yfinance news path use ET?
3. **Cache invalidation:** If the news provider changes from yfinance to tiingo, old cached files (from yfinance format) may have different field names. Will this cause the news analyst to break on cached yfinance data?
4. **Empty results for some dates:** Not every ticker has news every day. If Tiingo returns 0 articles for a date, the news analyst will still output signal=0, conf=0. Is there a risk this gets confused with "broken" state? Should we differentiate "no news available" from "news provider not configured"?
5. **API key security:** The plan puts the key in `.env`. Is this consistent with how other API keys (Gemini, Alpaca) are stored in this project?
6. **The word truncation rule:** Does the existing news analyst already handle >500 word articles? Or does this need to be added?
7. **Backtest reproducibility:** Once news cache is populated, subsequent backtests will use cached articles. But if we change `tiingo_lookback_hours` or `tiingo_max_articles`, the cache becomes stale. Should the cache key include these parameters?

### Task D — Check for interactions with recent fixes
1. **Neutral signal gate:** With news now producing non-zero signals, fewer ticker-days will be gated. The gate triggers when ALL 3 analysts return 0. If news starts returning 1 or -1, the gate fires less often → more LLM calls → higher cost. Estimate the impact.
2. **Conviction delta gate:** With 3 real inputs to the debate instead of 2, bull/bear convictions should have wider spread. But verify: does the bull researcher prompt actually reference news signals? Does the bear researcher? If they don't use news data, adding news won't change conviction deltas at all.
3. **Fundamentals enrichment:** No interaction expected, but verify the orchestrator doesn't have ordering dependencies.
4. **LLM cache invalidation:** Adding news articles to the news analyst prompt changes `user_prompt_hash`. This means ALL existing LLM cache entries for news_analyst are automatically invalidated. But does this cascade? Do researcher cache keys depend on analyst outputs? If yes, the entire cache is invalidated and the backtest re-calls all LLM agents — full cost, not just news.

---

## OUTPUT FORMAT

```
### TASK A: Existing News Data Path
[Exact findings with file:line references]
- Internal article schema: {field1: type, field2: type, ...}
- Cache location and mechanism: ...
- News analyst input format: ...

### TASK B: Plan Evaluation
For each of the 7 steps:
  Step N: [CORRECT / INCORRECT / PARTIALLY CORRECT]
  - What the plan says: ...
  - What the code actually does: ...
  - Required adjustment: ... (or "None")

### TASK C: Risks and Gaps
For each of the 7 risk questions:
  Risk N: [severity: LOW / MEDIUM / HIGH]
  - Finding: ...
  - Recommendation: ...

### TASK D: Interaction with Recent Fixes
For each of the 4 interaction checks:
  - Finding: ...
  - Impact: ...

### ADDITIONAL ISSUES DISCOVERED
[Anything the plan doesn't cover that you found in the code]

### REVISED IMPLEMENTATION PLAN
[Only if you disagree with the original plan — produce a corrected version]
[If the plan is correct, say "Original plan is sound — no revisions needed" and note any minor adjustments]
```

---

## FILES TO READ (minimum — read more if needed)

### Core news path
- `pipeline/pipeline.py` — the main file; find all news-related functions
- `pipeline/orchestrator.py` — where news fetching is called, how results flow to agents
- `agents/news_analyst.py` — what format it expects, how it handles empty input
- `prompts/news_analyst_v1.txt` — the prompt

### Debate layer (interaction check)
- `agents/bull_researcher.py` — does it receive news analyst output?
- `agents/bear_researcher.py` — does it receive news analyst output?
- `prompts/bull_researcher_v1.txt` — does it reference news?
- `prompts/bear_researcher_v1.txt` — does it reference news?

### Cache
- Search for `data/news` in the codebase — find all reads and writes
- `utils/llm_cache.py` — understand cache key construction, check if analyst outputs affect researcher cache keys

### Config
- `config/config.yaml` — current data section structure
- `.env.example` — existing env var pattern

### Context docs
- `context/data_pipeline.md` — documented news path
- `context/agents.md` — documented agent inputs

**Start by reading pipeline/pipeline.py to understand the complete news data flow. Everything else follows from there.**
