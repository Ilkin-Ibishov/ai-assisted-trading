# TASK: Swap Tiingo → Finnhub News Provider + 2025 Backtest Window

---

## PHASE 1 — CRITICAL ANALYSIS (mandatory before any code changes)

### Your Role
Before implementing anything, you are a **code auditor**. Read the codebase, verify every assumption in this spec, and produce a structured analysis report. **Do NOT write any code in Phase 1.**

### Analysis Tasks

#### A — Verify the existing Tiingo implementation
Read these files and document:
1. `pipeline/pipeline.py` — find `_fetch_tiingo_news()`. Document its exact signature, how it's called, what it returns.
2. `pipeline/pipeline.py` — find `fetch_news_for_day()`. Document the provider dispatch logic, where it branches, and confirm BOTH primary and fallback window calls go through the dispatch.
3. `config/config.yaml` — find `news_provider: "tiingo"` and all related config keys.
4. `.env.example` — find `TIINGO_API_KEY`.
5. `tests/test_tiingo.py` — count tests, list what they cover.
6. Confirm the internal article schema by reading `agents/news_analyst.py` → `_prepare_articles()`. List exact field names and types.

#### B — Evaluate this spec against the actual code
For each implementation step below, state:
- **CORRECT / INCORRECT / PARTIALLY CORRECT**
- What the spec assumes vs what the code actually does
- Any adjustments needed

Pay special attention to:
- Does the provider dispatch use an `if/elif` chain or a dict lookup or a function reference? Match the existing pattern.
- Does the rate limiting follow the same pattern as Tiingo's? Or is it different?
- Does the fallback window (when <2 articles) also go through the dispatch? Or does it call a specific function directly?
- Is `requests` already imported in `pipeline.py` (from the Tiingo implementation)? Or does it need adding?

#### C — Verify Finnhub API assumptions
The spec claims:
1. Endpoint: `GET https://finnhub.io/api/v1/company-news`
2. Params: `symbol`, `from` (YYYY-MM-DD), `to` (YYYY-MM-DD), `token`
3. Response fields: `category`, `datetime` (UNIX), `headline`, `id`, `image`, `related` (string), `source`, `summary`, `url`
4. `from`/`to` are date-only — no time component
5. `related` is a string, not an array
6. `datetime` is a UNIX timestamp, not ISO8601

**You cannot verify these by calling the API** (you don't have network access to finnhub.io). But check:
- Is `finnhub-python` referenced anywhere in `requirements.txt` already?
- Does the Tiingo implementation use `requests.get()` directly? If so, using `requests.get()` for Finnhub is consistent. If Tiingo uses an SDK, note that.
- Are there any timezone conversion utilities already in the codebase that handle UNIX timestamps?

#### D — Identify risks
1. **Client-side time filtering:** Finnhub returns all articles for a calendar day. The spec says to filter client-side for articles before 09:30 ET. Is this consistent with how the Tiingo implementation handles time windows? Or does Tiingo filter server-side?
2. **OHLCV data for 2025:** The current backtest uses 2022 data. Shifting to 2025 requires OHLCV data through March 2025. Check if `data/ohlcv/*.parquet` files exist and what date ranges they cover. Also check SPY and ^VIX.
3. **Cache compatibility:** If old Tiingo-cached files exist at `data/news/{ticker}/{date}.json` with Tiingo field names, and we switch to Finnhub, will the cache serve stale Tiingo-format data? Is there a risk of mixed formats in the cache directory?
4. **Fundamentals data for 2025:** The fundamentals analyst uses `yfinance.info` which returns current data. For a 2025 backtest, this is actually LESS biased than for 2022 (current ratios are closer to 2025 than to 2022). But check: does the fundamentals file cache at `data/fundamentals/{ticker}.json` need clearing?
5. **Test data assumptions:** Do existing backtest tests or fixtures assume 2022 dates? Will changing the backtest window break any tests?

### Phase 1 Output Format

```
### A: Existing Implementation Audit
[Findings with file:line references]

### B: Spec Evaluation
Step 1: [CORRECT / INCORRECT / PARTIALLY CORRECT]
  - Spec says: ...
  - Code actually: ...
  - Adjustment: ...
[Repeat for each step]

### C: Finnhub API Assumption Verification
[What can be verified, what cannot, flagged risks]

### D: Risks
[Each risk with severity and recommendation]

### Additional Findings
[Anything discovered that the spec doesn't cover]

### Recommendation
[Proceed as-is / Proceed with adjustments / Major revision needed]
```

**After producing the Phase 1 report, STOP. Do not proceed to Phase 2 until the user reviews and approves.**

---

## PHASE 2 — IMPLEMENTATION (only after Phase 1 approval)

### Step 1 — Dependencies and config

**requirements.txt:**
Add `finnhub-python>=2.4.0` (may not be used directly, but ensures the SDK is available if needed later).

Verify `requests>=2.28.0` is present (should be from Tiingo implementation).

**config/config.yaml:**
Change `news_provider: "tiingo"` → `news_provider: "finnhub"`

**.env.example:**
Add: `FINNHUB_API_KEY=your_finnhub_api_key_here`

**.env:**
Add actual Finnhub API key.

---

### Step 2 — Implement `_fetch_finnhub_news()`

Add to `pipeline/pipeline.py` alongside existing `_fetch_tiingo_news()`.

**Signature must match the existing fetch function pattern.** Read `_fetch_tiingo_news()` first — use the same parameter names and types.

**Key implementation details:**

1. **API call uses `requests.get()` directly** (not finnhub-python SDK) — consistent with Tiingo:
   ```python
   url = "https://finnhub.io/api/v1/company-news"
   params = {
       "symbol": ticker,
       "from": window_start.strftime("%Y-%m-%d"),
       "to": window_end.strftime("%Y-%m-%d"),
       "token": api_key,
   }
   ```

2. **CRITICAL — Client-side time filtering (lookahead safety):**
   Finnhub's `from`/`to` are date-only. The API returns ALL articles for those calendar days. You MUST filter results to only include articles where `datetime` (UNIX timestamp) falls within `[window_start, window_end]`:
   ```python
   pub_dt = datetime.fromtimestamp(art["datetime"], tz=ZoneInfo("America/New_York"))
   if not (window_start <= pub_dt <= window_end):
       continue  # skip — outside safe window
   ```
   **This is different from Tiingo which filters server-side.** If you skip this, articles published at 14:00 ET (after market open) will leak into the news analyst's input — a direct lookahead violation.

3. **Field mapping (must produce exact internal schema):**

   | Finnhub field | Internal field | Conversion |
   |---|---|---|
   | `headline` | `headline` | Direct |
   | `summary` | `summary` | + word truncation |
   | `url` | `url` | Direct |
   | `source` | `author` | **NOT "source"** |
   | `datetime` | `created_at` | UNIX → ET datetime → `.isoformat()` |
   | `related` | `symbols` | String → `[string]` list wrapping |

4. **Rate limiting:** 1.0s default sleep (60 calls/min limit). Configurable via `FINNHUB_RATE_LIMIT_SLEEP` env var.

5. **429 retry:** Single retry after 60s wait, matching Tiingo pattern.

6. **Word truncation:** Same `max_words` logic as Tiingo/yfinance paths.

---

### Step 3 — Update provider dispatch

Add `"finnhub"` to the existing dispatch in `fetch_news_for_day()`:

```python
if provider == "finnhub":
    _fetch = _fetch_finnhub_news
elif provider == "tiingo":
    _fetch = _fetch_tiingo_news
else:
    _fetch = _fetch_yfinance_news
```

**Verify that BOTH the primary fetch AND the fallback fetch use `_fetch`** — not a hardcoded function name.

---

### Step 4 — Tests

Add Finnhub-specific tests (in `tests/test_tiingo.py` renamed to `tests/test_news_providers.py`, or as a new `tests/test_finnhub.py`):

```python
# Schema tests
test_finnhub_returns_correct_schema()        # all 6 internal fields present
test_finnhub_source_maps_to_author()         # source → author, NOT source → source
test_finnhub_related_string_to_symbols_list() # "AAPL" → ["AAPL"]
test_finnhub_unix_timestamp_to_et_iso()      # UNIX → ET ISO8601

# Lookahead safety (CRITICAL)
test_finnhub_filters_articles_after_market_open()
    # 3 articles: 08:00 ET, 09:00 ET, 10:00 ET
    # window_end = 09:30 ET
    # Assert only 2 returned

# Error handling
test_finnhub_missing_api_key_returns_empty()
test_finnhub_network_error_returns_empty()
test_finnhub_429_retries_once()

# Dispatch
test_finnhub_dispatch_called_when_configured()
test_fallback_window_uses_finnhub_when_configured()

# Cache
test_finnhub_cache_written_with_internal_field_names()
    # Assert cached JSON has "author" not "source"
```

**Run:** `pytest tests/ -v --tb=short` — all pass.

---

### Step 5 — OHLCV data check for 2025

Before the backtest can run on 2025 dates, verify OHLCV data exists:

```python
python -c "
import pandas as pd
from pathlib import Path
for t in ['AAPL','MSFT','NVDA','JPM','XOM','SPY']:
    p = Path(f'data/ohlcv/{t}.parquet')
    if p.exists():
        df = pd.read_parquet(p)
        print(f'{t}: {df.index.min().date()} to {df.index.max().date()} ({len(df)} rows)')
    else:
        print(f'{t}: FILE NOT FOUND')
# Also check VIX
for t in ['^VIX']:
    p = Path(f'data/ohlcv/{t}.parquet')
    if p.exists():
        df = pd.read_parquet(p)
        print(f'{t}: {df.index.min().date()} to {df.index.max().date()} ({len(df)} rows)')
    else:
        print(f'{t}: FILE NOT FOUND')
"
```

If data doesn't cover through March 2025:
- Run the existing OHLCV fetch script to update all tickers through today
- Ensure SPY and ^VIX are also updated (required for regime detection)
- Report the new date ranges

---

### Step 6 — Smoke test

```python
python -c "
from pipeline.pipeline import fetch_news_for_day
articles = fetch_news_for_day('AAPL', '2025-03-10')
print(f'Articles: {len(articles)}')
for a in articles[:3]:
    print(f'  [{a[\"author\"]}] {a[\"headline\"][:80]}')
    print(f'    created_at: {a[\"created_at\"]}')
    print(f'    symbols: {a.get(\"symbols\", [])}')
print(f'\\nField names in first article: {list(articles[0].keys()) if articles else \"NO ARTICLES\"}')
"
```

**MUST verify:**
- Articles returned > 0
- `author` field populated (not empty, not "source")
- `created_at` is ET timezone
- `symbols` is a list (not a string)
- No `source`, `datetime`, `related` keys in output (those are Finnhub raw fields, not internal)
- Cache file created at `data/news/AAPL/2025-03-10.json`
- Second run reads from cache

---

## Session-End Checklist

1. **List every file created or modified**
2. **`pytest tests/ -v --tb=short`** — all pass, report exact count
3. **Update TECHNICAL_DEBT.md:**
   - H-05 → In Progress (Finnhub integrated for recent dates; historical dataset coverage deferred)
4. **Update PROJECT_SPEC.md Section 2:**
   - Change historical news row to: `Historical news | Finnhub free tier (~1yr back) + open datasets (deferred for older periods)`
5. **Update context/data_pipeline.md** — document Finnhub provider, client-side time filtering, rate limits
6. **Append to changes_log.md** — `date "+%Y-%m-%d %H:%M:%S"` first
7. **Append to WALKTHROUGH.md**
8. **Report OHLCV data availability for 2025** — if data needs fetching, document what's needed
9. **Do NOT run the backtest** — that happens after review of this session's output
