# CONTEXT: Known Limitations & Technical Debt
# Load this module when working on: backtest analysis, performance reporting,
# any task that interprets backtest results, or live deployment planning.
# This file exists so the AI agent never reports backtest results without caveats.

---

## HIGH Severity

### Survivorship Bias
Universe of 20 stocks selected as of today. Stocks that were in S&P 500
during the backtest period but later dropped are excluded. Backtest results
are inflated.

- **Fix:** Use point-in-time S&P 500 membership data (Step 28)
- **Required before:** treating backtest as ground truth

### Fundamentals Lookahead Bias
`yfinance.info` returns current P/E, FCF, revenue growth — not historical
values. Backtesting 2022 with 2026 data is future knowledge.

- **Fix:** Rebuild fundamentals agent using SEC EDGAR historical filings (Step 27)
- **Required before:** trusting fundamentals signals in backtest
- **Current workaround:** interpret fundamentals backtest results as unreliable

### Model Inconsistency (Gemini backtest vs Claude live)
Gemini and Claude make systematically different decisions on the same inputs.
Backtest performance with Gemini does NOT predict live performance with Claude.

- **Mitigation:** Technical-only backtest (disable news + fundamentals) gives
  cleaner signal since indicators are deterministic
- **Mitigation:** Paper trading forward gives true Claude performance data
- **Required before:** using backtest to set live parameters

---

## MEDIUM Severity

### NYSE Holidays Not Handled
Backtester uses `pd.bdate_range` (business days) but does not exclude NYSE
holidays (Christmas, Thanksgiving, MLK Day, etc). Scheduler may attempt
to run on these days.

- **Fix:** Integrate `pandas_market_calendars` or `exchange_calendars` (Step 20)
- **Required before:** unattended live scheduler operation

### API Cost vs Portfolio Size
Live Claude calls for 20 tickers cost ~$0.96/day = ~$20/month. On a $200
portfolio this is 10% monthly drag before any trades.

- **Mitigation:** Reduce to 10 tickers (~$0.48/day)
- **Mitigation:** Neutral signal gate skips expensive researcher/trader calls
- **Required before:** claiming the system is profitable

### Correlated Drawdowns
30% max exposure rule assumes stocks move independently. In a market crash,
all 20 stocks fall simultaneously. Real portfolio risk may be higher.

- **Fix:** Add sector concentration limit — max 3 tickers from same sector
  held simultaneously (Step 21)
- **Required before:** live trading at meaningful capital

### Historical News Coverage
Alpaca News API free tier covers only 2 years back. News signals cannot
be backtested beyond this window.

- **Fix:** Paid Alpaca plan, or alternative provider (Benzinga, Tiingo)
- **Current workaround:** disable news agent in backtest

---

## LOW Severity

### Gemini FutureWarning
google-genai SDK emits Python 3.17 deprecation warnings from internal
dependencies. Not actionable on our side. Monitor for SDK updates.

### SQLite Concurrency
SQLite does not support concurrent writes. If scheduler and dashboard
both write simultaneously, writes may queue. Acceptable for single-user
local deployment. Not acceptable for multi-user or cloud deployment.

- **Fix:** Migrate to PostgreSQL for production

### LOW — Gemini Model Deprecation Risk

Google deprecates Gemini model versions without long notice periods.
`gemini-2.0-flash` was deprecated and returns 404 for new API keys as of
early 2026. `gemini-2.5-flash` is the current successor.

- **Mitigation:** Model strings live in `config.yaml` only — never hardcoded.
  Updating to a new Gemini model requires changing one config value.
- **Monitor:** https://ai.google.dev/gemini-api/docs/models
- **Action required:** Check model availability before each new project phase.

---

## Mandatory Caveat for Backtest Reporting

Any backtest metric reported MUST include these notes:
1. Survivorship bias present — results are inflated
2. Fundamentals data is unreliable (future knowledge)
3. Gemini backtest ≠ Claude live performance

Never report backtest Sharpe ratio as if it were live performance.
(Engineering Rule 16 in PROJECT_SPEC.md Section 27)
