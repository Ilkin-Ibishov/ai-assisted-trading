# TASK: News Article Quality Filters (Relevance, Empty Summary, Deduplication)

## Context
The news layer audit found that ~80% of Finnhub articles tagged to a ticker are NOT about that company. The LLM is producing signals from noise. Three filters are needed before the news analyst receives articles.

---

## PHASE 1 — CRITICAL ANALYSIS (mandatory before any code changes)

### Your Role
Read the code, verify the audit findings, and confirm where exactly these filters should be inserted in the pipeline. **Do NOT write any code in Phase 1.**

### Analysis Tasks

#### A — Verify the audit findings
1. Read 3-5 cached article files from `data/news/` (AAPL, JPM, NVDA, XOM, MSFT — whichever exist).
2. For each file, count: how many articles are genuinely about the ticker vs. tangentially related vs. completely irrelevant?
3. How many articles have empty/whitespace/URL-only summaries?
4. How many duplicate or near-duplicate stories exist across the sampled files?
5. Do your findings match the audit's claim of "~80% irrelevant"? Be precise.

#### B — Identify the correct insertion point
Read `pipeline/pipeline.py` — specifically `fetch_news_for_day()`. The filters must run:
- AFTER fetching articles from the provider (Finnhub/Tiingo/yfinance)
- AFTER the cache read (so cached articles also get filtered on read)
- BEFORE the articles are returned to the orchestrator

Or should filters run:
- BEFORE the cache write (so only clean articles are cached)?

Think about the tradeoffs:
- If we filter before cache write: cache stores clean data, but if we change filter logic later, we need to re-fetch from API (cache is "permanently filtered")
- If we filter after cache read: cache stores raw data, filters are re-applied every run, filter logic can be tuned without re-fetching

Which is better? Justify.

#### C — Evaluate the proposed filters
For each filter, assess:

**Filter 1 — Ticker relevance:**
- The spec proposes checking if ticker symbol OR company name appears in the headline.
- Is headline-only sufficient? Or should we also check the summary?
- What about edge cases: "Apple" appears in "Apple Hospitality REIT" — false positive. "JPM" appears in "JPMorgan hosts conference for CSX Corp" — technically mentions JPM but the article is about CSX.
- Would checking if the ticker/company name appears in the HEADLINE (not just summary) be a strong enough filter?
- What about the `symbols` field (mapped from Finnhub `related`)? If `related` = "AAPL,NVDA,MSFT", should we only keep articles where our ticker is the FIRST symbol listed?

**Filter 2 — Empty summary:**
- The spec proposes `len(summary.strip().split()) < 10` → discard.
- Check the actual data: what word counts do the garbage articles have? Is 10 the right threshold, or should it be 15? Or 5?
- Should we also strip URLs from the summary before counting words?

**Filter 3 — Deduplication:**
- The spec proposes headline word-set Jaccard similarity > 0.6 → keep longer article.
- Is Jaccard on headlines sufficient? Or do we need to check summaries too?
- What's the computational cost? With 10 articles, it's 45 pairwise comparisons — trivial.
- Should we lowercase and remove stop words before comparison?

#### D — Check for side effects
1. If filtering reduces articles to 0, what happens downstream? Does the news analyst handle empty input gracefully? (It should — this was the pre-Finnhub behavior.)
2. If filtering reduces articles to 1-2, does the 48h fallback window trigger? Read the fallback logic: does it check article count BEFORE or AFTER filtering?
3. Do any tests in `tests/test_finnhub.py` or `tests/test_tiingo.py` assume a specific article count that would break with filtering?

### Phase 1 Output Format

```
### A: Audit Findings Verification
[Your own count from reading cached files]
[Agree/disagree with "80% irrelevant" claim]

### B: Filter Insertion Point
[Recommendation with justification]

### C: Filter Evaluation
Filter 1: [Assessment + recommended adjustments]
Filter 2: [Assessment + recommended threshold]
Filter 3: [Assessment + recommended approach]

### D: Side Effects
[Findings on edge cases]

### Recommendation
[Proceed as-is / Adjust filters / Different approach needed]
```

**STOP after Phase 1. Wait for user review.**

---

## PHASE 2 — IMPLEMENTATION (only after Phase 1 approval)

### Step 1 — Company name lookup

Add a constant to `pipeline/pipeline.py` (or `config/loader.py` if that's where constants live):

```python
# Ticker → company name(s) for relevance filtering
# Include common variations and abbreviations
TICKER_NAMES: dict[str, list[str]] = {
    "AAPL": ["Apple"],
    "MSFT": ["Microsoft"],
    "NVDA": ["Nvidia", "NVIDIA"],
    "JPM": ["JPMorgan", "JP Morgan", "J.P. Morgan"],
    "XOM": ["Exxon", "ExxonMobil"],
    "GOOGL": ["Google", "Alphabet"],
    "AMZN": ["Amazon"],
    "META": ["Meta", "Facebook"],
    "TSLA": ["Tesla"],
    "V": ["Visa"],
    "UNH": ["UnitedHealth"],
    "LLY": ["Eli Lilly", "Lilly"],
    "JNJ": ["Johnson & Johnson", "Johnson and Johnson"],
    "WMT": ["Walmart"],
    "MA": ["Mastercard"],
    "PG": ["Procter & Gamble", "Procter and Gamble"],
    "HD": ["Home Depot"],
    "MRK": ["Merck"],
    "AVGO": ["Broadcom"],
    "CVX": ["Chevron"],
    "SPY": ["S&P 500", "S&P500"],
}
```

This covers the full 20-ticker universe plus SPY. If the agent finds a better location for this (e.g., config.yaml), adapt accordingly.

### Step 2 — Implement filter functions

Add to `pipeline/pipeline.py`:

```python
def _filter_articles_by_relevance(
    articles: list[dict],
    ticker: str,
) -> list[dict]:
    """Remove articles not genuinely about the target ticker.
    
    Checks if ticker symbol or company name appears in headline.
    Falls back to checking summary if headline has no match.
    """
    names = TICKER_NAMES.get(ticker, [])
    search_terms = [ticker.upper()] + [n.lower() for n in names]
    
    filtered = []
    for art in articles:
        headline = (art.get("headline", "") or "").lower()
        summary = (art.get("summary", "") or "").lower()
        
        # Check headline first (stronger signal)
        # Then check first sentence of summary as fallback
        text_to_check = headline + " " + summary[:200]
        
        if any(term.lower() in text_to_check for term in search_terms):
            filtered.append(art)
    
    if not filtered and articles:
        log.info("Relevance filter removed all %d articles for %s", len(articles), ticker)
    elif len(filtered) < len(articles):
        log.info("Relevance filter: %d/%d articles kept for %s", 
                 len(filtered), len(articles), ticker)
    
    return filtered


def _filter_empty_summaries(articles: list[dict], min_words: int = 10) -> list[dict]:
    """Remove articles with empty, whitespace-only, or URL-only summaries."""
    import re
    
    filtered = []
    for art in articles:
        summary = art.get("summary", "") or ""
        # Strip URLs before counting
        clean = re.sub(r'https?://\S+', '', summary).strip()
        if len(clean.split()) >= min_words:
            filtered.append(art)
    
    return filtered


def _deduplicate_articles(articles: list[dict], threshold: float = 0.6) -> list[dict]:
    """Remove near-duplicate articles based on headline similarity.
    
    Uses Jaccard similarity on lowercased word sets.
    Keeps the article with the longer summary.
    """
    if len(articles) <= 1:
        return articles
    
    # Build word sets for each headline
    word_sets = []
    for art in articles:
        headline = (art.get("headline", "") or "").lower()
        words = set(headline.split()) - {"the", "a", "an", "and", "or", "in", "on", "at", "to", "for", "of", "is", "are", "was"}
        word_sets.append(words)
    
    # Mark duplicates (keep the one with longer summary)
    to_remove = set()
    for i in range(len(articles)):
        if i in to_remove:
            continue
        for j in range(i + 1, len(articles)):
            if j in to_remove:
                continue
            if not word_sets[i] or not word_sets[j]:
                continue
            intersection = word_sets[i] & word_sets[j]
            union = word_sets[i] | word_sets[j]
            jaccard = len(intersection) / len(union) if union else 0
            
            if jaccard > threshold:
                # Keep the one with longer summary
                len_i = len((articles[i].get("summary", "") or "").split())
                len_j = len((articles[j].get("summary", "") or "").split())
                to_remove.add(j if len_i >= len_j else i)
    
    return [art for idx, art in enumerate(articles) if idx not in to_remove]
```

### Step 3 — Insert filters into the pipeline

In `fetch_news_for_day()`, AFTER the cache read and AFTER any API fetch, but BEFORE returning:

```python
# Apply quality filters (run on every read, including cached data)
articles = _filter_empty_summaries(articles, min_words=10)
articles = _filter_articles_by_relevance(articles, ticker)
articles = _deduplicate_articles(articles, threshold=0.6)
```

**Order matters:**
1. Empty summary filter first (cheapest, removes garbage)
2. Relevance filter second (removes off-topic)
3. Dedup last (operates on clean, relevant set)

**Filters run AFTER cache read** — raw data stays in cache, filters are re-applied every run. This allows tuning filter parameters without re-fetching from API.

### Step 4 — Config flags (optional but recommended)

Add to `config/config.yaml` under `data:`:

```yaml
news_filters:
  relevance_enabled: true
  empty_summary_min_words: 10
  dedup_enabled: true
  dedup_threshold: 0.6
```

Read these in `fetch_news_for_day()` so filters can be disabled for debugging.

### Step 5 — Prompt improvements (small, do alongside filters)

**In `prompts/news_analyst_v1.txt`**, add after the existing instructions:

```
ARTICLE AGE: Articles more than 12 hours before market open are likely already priced in. Weight recent articles (last 6 hours) more heavily than older ones.

SOURCE QUALITY: Weight institutional sources (Reuters, Bloomberg, AP, WSJ) higher than aggregator sources (Yahoo Finance, Benzinga, SeekingAlpha). Opinion pieces and listicles should carry less weight than original reporting.

THIN COVERAGE: If you receive only 1-2 articles, lower your confidence proportionally. A single article, regardless of sentiment, should not produce confidence above 0.5.
```

### Step 6 — Tests

Add to appropriate test file:

```python
# Relevance filter tests
def test_relevance_filter_keeps_relevant_article():
    """Article with ticker in headline is kept."""
    articles = [{"headline": "Apple Reports Record Revenue", "summary": "Apple Inc..."}]
    result = _filter_articles_by_relevance(articles, "AAPL")
    assert len(result) == 1

def test_relevance_filter_removes_irrelevant_article():
    """Article about different company is removed."""
    articles = [{"headline": "Nvidia Tops Chip Market", "summary": "Nvidia Corp..."}]
    result = _filter_articles_by_relevance(articles, "AAPL")
    assert len(result) == 0

def test_relevance_filter_uses_company_name():
    """'JPMorgan' in headline matches JPM ticker."""
    articles = [{"headline": "JPMorgan Earnings Beat Expectations", "summary": "..."}]
    result = _filter_articles_by_relevance(articles, "JPM")
    assert len(result) == 1

def test_relevance_filter_checks_summary_fallback():
    """If headline doesn't match, checks first 200 chars of summary."""
    articles = [{"headline": "Big Bank Results", "summary": "JPMorgan Chase reported..."}]
    result = _filter_articles_by_relevance(articles, "JPM")
    assert len(result) == 1

def test_relevance_filter_returns_empty_gracefully():
    """All articles filtered out → returns empty list, no crash."""
    articles = [{"headline": "Random Corp News", "summary": "Not about Apple"}]
    result = _filter_articles_by_relevance(articles, "AAPL")
    assert result == []

# Empty summary filter tests
def test_empty_filter_removes_whitespace_only():
    articles = [{"headline": "Test", "summary": "   \n\n\n  "}]
    result = _filter_empty_summaries(articles, min_words=10)
    assert len(result) == 0

def test_empty_filter_removes_url_only():
    articles = [{"headline": "Test", "summary": "https://news.example.com/article/12345"}]
    result = _filter_empty_summaries(articles, min_words=10)
    assert len(result) == 0

def test_empty_filter_keeps_substantive_summary():
    articles = [{"headline": "Test", "summary": "Apple reported quarterly earnings that exceeded analyst expectations by a wide margin."}]
    result = _filter_empty_summaries(articles, min_words=10)
    assert len(result) == 1

# Dedup tests
def test_dedup_removes_near_identical_headlines():
    articles = [
        {"headline": "Nvidia Revenue Hits Record $150 Billion", "summary": "Full article..."},
        {"headline": "Nvidia Revenue Hits Record $150B in 2025", "summary": "Short."},
    ]
    result = _deduplicate_articles(articles, threshold=0.6)
    assert len(result) == 1
    assert "Full article" in result[0]["summary"]  # kept longer

def test_dedup_keeps_different_stories():
    articles = [
        {"headline": "Apple Reports Earnings", "summary": "..."},
        {"headline": "Microsoft Azure Growth Slows", "summary": "..."},
    ]
    result = _deduplicate_articles(articles, threshold=0.6)
    assert len(result) == 2

def test_dedup_handles_single_article():
    articles = [{"headline": "Test", "summary": "..."}]
    result = _deduplicate_articles(articles, threshold=0.6)
    assert len(result) == 1

# Integration test
def test_full_filter_pipeline_on_noisy_data():
    """Simulate the real Finnhub problem: 10 articles, most irrelevant."""
    articles = [
        {"headline": "Apple Cuts China App Store Fees", "summary": "Apple Inc announced a reduction in fees for Chinese developers to 25 percent."},
        {"headline": "Steve Jobs Worried His Porsche", "summary": "A historical anecdote about the late Apple founder."},
        {"headline": "Nvidia Tops Chip Market", "summary": "Nvidia Corporation reported record revenue."},
        {"headline": "Great Magnificent 7 Breakup", "summary": "Sector ETF commentary about tech stocks."},
        {"headline": "Apple Watch Patent Victory", "summary": "Apple won a patent dispute regarding its smartwatch design in a federal court ruling."},
        {"headline": "", "summary": "   "},
        {"headline": "S&P 500 Down But Tech ETFs Up", "summary": "https://example.com/article"},
        {"headline": "Apple Cuts China Fees to 25%", "summary": "Apple reducing developer fees in China."},  # near-dup of #1
        {"headline": "Olaplex Hair Care Results", "summary": "Olaplex reported quarterly earnings."},
        {"headline": "Buy American Express Stock", "summary": "Warren Buffett portfolio analysis."},
    ]
    
    # Run full pipeline
    result = _filter_empty_summaries(articles, min_words=10)
    result = _filter_articles_by_relevance(result, "AAPL")
    result = _deduplicate_articles(result, threshold=0.6)
    
    # Should keep: Apple Cuts China (original), Apple Watch Patent Victory
    # Steve Jobs Porsche has "Apple" in summary context — might pass relevance
    # Near-dup of Apple Cuts should be removed
    assert len(result) <= 4  # at most 4 after all filters
    assert all("headline" in a for a in result)
```

### Step 7 — Smoke test with filters

After implementation, run:

```python
python -c "
from pipeline.pipeline import fetch_news_for_day
for ticker in ['AAPL', 'MSFT', 'NVDA', 'JPM', 'XOM']:
    articles = fetch_news_for_day(ticker, '2026-03-19')
    print(f'{ticker}: {len(articles)} articles after filtering')
    for a in articles[:3]:
        print(f'  [{a[\"author\"]}] {a[\"headline\"][:80]}')
    print()
"
```

**Manually inspect the output.** Are the remaining articles genuinely about each ticker? This is the most important verification — more important than test counts.

### Run tests:
```bash
pytest tests/ -v --tb=short
```

---

## Session-End Checklist

1. List every file created or modified
2. `pytest tests/ -v --tb=short` — all pass, report count
3. Show the smoke test output with before/after article counts
4. Update TECHNICAL_DEBT.md — add note under H-05 about news quality filters
5. Update context/data_pipeline.md — document filtering pipeline
6. Append to changes_log.md with real timestamp
7. **Do NOT run the backtest** — bring the smoke test output back for review first
