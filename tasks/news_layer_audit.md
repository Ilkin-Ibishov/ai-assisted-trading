# AUDIT TASK — News Signal Layer: End-to-End Business Logic Review

## Your Role
You are a **senior trading systems architect and signal quality analyst**. This is NOT a code review — it is a business logic audit. You are evaluating whether the news signal layer, from data acquisition through LLM processing to trade decision impact, is **logically sound, optimally designed, and likely to produce genuine trading alpha**.

**RULES:**
1. Read every file listed. Form opinions based on what the code ACTUALLY does, not what docs say it should do.
2. Challenge every assumption — about data quality, LLM behavior, signal value, and pipeline design.
3. Be brutally honest. If something is theater (looks good but adds no value), say so.
4. Think like a skeptical portfolio manager who's asking: "Why should I trust this signal?"

---

## AUDIT AREA 1 — Data Quality: What does Finnhub actually give us?

### Read:
- `pipeline/pipeline.py` — find `_fetch_finnhub_news()`, examine what fields we extract and what we discard
- `data/news/` — look at a few cached JSON files from the smoke test to see real Finnhub article data

### Questions to answer:

1. **Article content depth:** Look at actual cached articles. How long are the `summary` fields? Are they 1-2 sentences or full paragraphs? Is there enough semantic content for an LLM to extract meaningful sentiment, or is it just headline repetition?

2. **Source quality:** What sources does Finnhub aggregate? Look at the `author` (mapped from Finnhub `source`) field in cached articles. Is it Reuters, Bloomberg, CNBC? Or is it low-quality SEO content farms and press release wires? Source quality directly affects signal reliability.

3. **Coverage consistency:** Does every ticker get articles every day? Or are some tickers (e.g., XOM, JPM) sparsely covered compared to AAPL and NVDA? Inconsistent coverage means the news analyst produces high-confidence signals for some tickers and zero-value defaults for others — creating systematic bias.

4. **Timeliness relevance:** Our time window is midnight-to-09:30 ET. How many articles actually fall in this window vs. being fetched from the 48h fallback? If most articles are from yesterday afternoon, the "news" is already priced in by market open.

5. **Duplicate and near-duplicate articles:** Do multiple sources publish essentially the same story? If Finnhub returns 10 articles and 7 are the same earnings report from different outlets, the LLM sees artificial consensus. This inflates confidence without adding information.

6. **Article relevance to the specific ticker:** Finnhub's `related` field tags articles with tickers. But is the tagging accurate? Does an article about "the tech sector" get tagged to every tech stock? If so, AAPL and NVDA receive identical "news" signals — no differentiation.

---

## AUDIT AREA 2 — LLM Processing: What does the news analyst actually do with articles?

### Read:
- `agents/news_analyst.py` — full file, especially `analyze()`, `_prepare_articles()`, `_build_user_prompt()`
- `prompts/news_analyst_v1.txt` — the complete prompt
- `agents/base.py` — `_call_llm()`, understand how the LLM response is parsed

### Questions to answer:

1. **Prompt design quality:** Read the news analyst prompt. Is it asking the LLM to do something meaningful, or is it a vague "analyze sentiment" instruction? Does it specify:
   - How to weigh conflicting articles (bullish headline + bearish headline)?
   - How to handle thin coverage (1-2 articles vs 10)?
   - How to differentiate material news (earnings, M&A) from noise (analyst opinions, sector commentary)?
   - How to assign confidence relative to article quality and quantity?

2. **Input format:** How are articles formatted in the prompt? Are they just dumped as raw text, or structured with metadata (source, timestamp, relevance)? Does the LLM know which source published each article? Source credibility matters — a Reuters report and a random blog post should not carry equal weight.

3. **Signal granularity:** The news analyst outputs signal (-1, 0, 1) and confidence (0.0-1.0). Is this granularity appropriate? Three states (bearish/neutral/bullish) might be too coarse. Consider: most days, news for a stock is mildly positive or mildly negative. Forcing it to -1/0/1 loses nuance. Does the confidence score compensate for this?

4. **The "no news = neutral" assumption:** When Finnhub returns 0 articles, the analyst outputs signal=0, confidence=0.0. Is "no news" truly neutral? In some contexts, absence of news IS the signal (e.g., a company under investigation going quiet). Is this a meaningful concern for our universe of mega-caps, or is it fine?

5. **Article count impact on signal quality:** If the analyst receives 1 article vs 10 articles, does the prompt instruct it to adjust confidence accordingly? A single bearish article from an unknown source should not produce signal=-1, confidence=0.8.

6. **Truncation impact:** Articles >500 words are truncated to 150 words. What information is lost? If the key detail is in paragraph 4 of a 600-word article, it's gone. How often does this truncation fire on Finnhub data specifically? (Check actual article lengths in cached data.)

---

## AUDIT AREA 3 — Signal Flow: How does news actually affect trade decisions?

### Read:
- `pipeline/orchestrator.py` — how news analyst output flows to researchers
- `agents/bull_researcher.py` — how it receives and uses news data
- `agents/bear_researcher.py` — same
- `prompts/bull_researcher_v1.txt` — the "NEWS CATALYST" section
- `prompts/bear_researcher_v1.txt` — the "NEWS RISK" section  
- `agents/trader.py` — how researcher outputs (informed by news) affect final decision

### Questions to answer:

1. **Information bottleneck:** The news analyst produces a 3-sentence summary and a key_fact. The researchers receive ONLY these, not the raw articles. Is the summary faithful? Does it preserve the most decision-relevant information? Or does summarization destroy the signal?

2. **Signal amplification or dampening:** Trace a concrete example. If news analyst outputs signal=1, confidence=0.7 with summary="Strong Q4 earnings beat", how does this flow through?
   - Does the bull researcher incorporate it as a key argument?
   - Does the bear researcher acknowledge and rebut it?
   - Does the trader weigh it appropriately against technical and fundamental signals?
   - Or does it get lost in the noise of the longer prompt?

3. **News vs. technical disagreement:** What happens when news is bullish but technicals are bearish? Does the system have a principled way to resolve this, or does it depend on LLM mood? Check: is there any prompt instruction about how to weigh conflicting analyst signals?

4. **Staleness risk:** The 48h fallback window means some "news" is 2 days old. By the time the trader makes a decision, has the market already reacted? Is there any prompt instruction or logic that accounts for article age?

5. **Regime interaction:** Does the news analyst receive market regime information? If we're in a BEAR regime, should bullish news for an individual stock be discounted (swimming against the tide)? Or is the news analyst regime-agnostic and the regime filtering happens elsewhere?

---

## AUDIT AREA 4 — Cost-Benefit: Is the news layer worth the complexity?

### Questions to answer (analytical, not code-based):

1. **Marginal signal value:** The system ran 3 months of backtesting without news, producing 11 trades at -$36.81. The conviction delta gate blocked most trades because the 2-analyst debate produced tied convictions. Adding news should widen deltas. But will the news signal be CORRECT, or will it just add noise that randomly breaks ties?

2. **LLM cost scaling:** Each ticker-day that passes the neutral gate now runs 6 LLM calls instead of being gated. With news non-zero 56% of the time, the neutral gate fires much less. Estimate the cost increase per backtest quarter with real news vs without.

3. **Lookahead bias in LLM knowledge:** The LLM (Gemini 2.5 Flash) was trained on data through 2024-2025. For a 2025 Q3 backtest, the LLM already "knows" what happened to these stocks. When it reads a news article about NVDA from July 2025, it already knows how the stock performed afterward. This is a fundamental, unfixable bias in LLM-based backtesting. How severe is it? Does the news layer make it worse (by giving the LLM more context to anchor on) or is it irrelevant (because the LLM would hallucinate the same direction regardless)?

4. **Alternative approaches:** Instead of passing raw articles to an LLM for sentiment analysis, could we:
   - Use a simple rule-based keyword scorer (faster, cheaper, deterministic)?
   - Use a pre-trained sentiment model like FinBERT (no API cost, runs locally)?
   - Just use article COUNT as a proxy (more articles = more attention = more volatility)?
   Would any of these be more reliable than an LLM reading summaries?

5. **Signal attribution:** After the backtest, how will we know if news HELPED? What metrics would prove that trades with strong news signals outperform trades with weak/absent news signals? Is the evaluation framework (M-06, M-07) designed to answer this?

---

## AUDIT AREA 5 — Optimality: Is the pipeline designed correctly?

### Questions to answer:

1. **Article selection:** We fetch 10 articles and pass all of them to the LLM. Should we pre-filter? For example:
   - Remove articles shorter than 20 words (likely just a headline with no content)
   - Remove duplicate stories (same headline from different sources)
   - Prioritize articles from high-quality sources
   - Only pass the 3-5 most relevant articles instead of 10

2. **Prompt token efficiency:** How many tokens does the news analyst prompt consume with 10 articles? Is this efficient relative to the signal quality produced? Could the same signal be extracted from 3 articles at 1/3 the token cost?

3. **Caching strategy:** News articles are cached at `data/news/{ticker}/{date}.json`. The LLM response is cached separately in `llm_response_cache`. If we change the news analyst prompt, the LLM cache invalidates but the news cache stays. Is this the right granularity?

4. **Sequential vs. parallel execution:** Are the 3 analysts called sequentially or in parallel? If sequential, the news analyst's latency adds directly to the pipeline. Could analysts run in parallel? What's the current execution time per ticker-day?

---

## OUTPUT FORMAT

```
### AUDIT AREA 1: Data Quality
[Findings with specific evidence from cached articles]
[Verdict: ADEQUATE / CONCERNING / INSUFFICIENT]

### AUDIT AREA 2: LLM Processing
[Findings with prompt analysis and file:line references]
[Verdict: WELL-DESIGNED / NEEDS IMPROVEMENT / FUNDAMENTALLY FLAWED]

### AUDIT AREA 3: Signal Flow
[Findings tracing the complete signal path]
[Verdict: EFFECTIVE / LEAKY / BROKEN]

### AUDIT AREA 4: Cost-Benefit
[Analysis with estimates]
[Verdict: WORTH IT / MARGINAL / NOT WORTH IT]

### AUDIT AREA 5: Optimality
[Findings with specific improvement proposals]
[Verdict: OPTIMAL / IMPROVABLE / WASTEFUL]

### CRITICAL ISSUES (must fix before backtest)
[Numbered list, if any]

### IMPROVEMENTS (should fix, but not blocking)
[Numbered list with estimated effort]

### OVERALL VERDICT
[One paragraph: should we run the full backtest now, or fix issues first?]
```

---

## FILES TO READ

### News data path
- `pipeline/pipeline.py` — full news fetching flow
- `data/news/` — actual cached Finnhub articles (read 3-5 files)
- `agents/news_analyst.py` — full file
- `prompts/news_analyst_v1.txt` — full prompt

### Signal flow
- `pipeline/orchestrator.py` — how outputs flow between agents
- `agents/bull_researcher.py` + `prompts/bull_researcher_v1.txt`
- `agents/bear_researcher.py` + `prompts/bear_researcher_v1.txt`
- `agents/trader.py` + `prompts/trader_v1.txt`

### Supporting
- `config/config.yaml` — all news-related config
- `utils/llm_cache.py` — cache key construction
- `context/agents.md` — documented agent contracts
- `context/data_pipeline.md` — documented news flow

**Start with the cached Finnhub articles in `data/news/`. Real data quality comes before everything else.**
