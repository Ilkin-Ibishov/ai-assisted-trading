# Analyst Tests — tests/test_analysts.py

All LLM calls must be mocked. Never call the Claude API in tests.
Mock `_call_llm` to return a pre-written valid JSON string.
Use the exact JSON schema defined in `context/agents.md` for each agent's output.

Depends on: `conftest.py` (`sample_ohlcv_df`, `sample_news` fixtures)
Source under test: `agents/technical_analyst.py`, `agents/news_analyst.py`, `agents/fundamentals_analyst.py`
Mocking: `_call_llm`, `yf.Ticker`

---

## Technical Analyst (5 tests)

### test_compute_indicators_returns_no_pandas_objects
**THE CRITICAL BOUNDARY TEST.**
Call `_compute_indicators(sample_ohlcv_df())`. For every value
in the returned dict, assert:
```python
assert not isinstance(val, (pd.Series, pd.DataFrame))
```
If this fails, raw pandas objects are crossing into the LLM.

### test_compute_indicators_has_all_required_keys
Returned dict contains exactly these keys: `close`, `prev_close`,
`price_change_pct`, `sma50`, `sma200`, `golden_cross`, `rsi`, `high_5d`,
`low_5d`, `volume_avg_5d`, `data_points`.

### test_compute_indicators_60_rows_produces_real_sma50_and_rsi
With 60 rows, `sma50` must be a float (not `"N/A"`) and `rsi` must
be a float between 0 and 100 (not `"N/A"`). `sma200` may be `"N/A"`.

### test_compute_indicators_10_rows_degrades_gracefully
Pass a 10-row DataFrame. `sma50` must be `"N/A"` and `golden_cross`
must be `"N/A"`. Must not raise.

### test_build_user_prompt_contains_ticker_and_regime
`_build_user_prompt("AAPL", "2024-03-15", indicators_dict, "BULL")`
output must contain `"AAPL"` and `"BULL"`.

---

## Technical Analyst — LLM output (2 tests)

### test_build_user_prompt_contains_no_dataframe_repr
The returned string must not contain `"DataFrame"` or `"Series"`.

### test_analyst_output_signal_is_valid
Mock `_call_llm` to return valid JSON with `signal=1`. The
returned `AnalystOutput.signal` must be exactly `1` (int).

### test_analyst_output_confidence_clamped
Mock `_call_llm` to return `confidence=1.8`. The returned
`AnalystOutput.confidence` must be `1.0`.

---

## News Analyst (4 tests)

### test_prepare_articles_truncates_over_500_words
Create an article with a 600-word summary. After
`_prepare_articles()`, the result must be <= 150 words.

### test_prepare_articles_preserves_short_articles
A 50-word article must not be modified by `_prepare_articles()`.

### test_build_user_prompt_numbers_articles_correctly
With 3 articles, the prompt must contain the substrings
`"Article 1"`, `"Article 2"`, `"Article 3"`.

### test_empty_news_list_returns_neutral_signal
Mock fetch_news returning `[]`. The agent must return
`AnalystOutput` with `signal=0` and `confidence <= 0.3`
without raising.

---

## Fundamentals Analyst (5 tests)

### test_fetch_fundamentals_empty_info_returns_none_values
Mock `yf.Ticker(ticker).info` to return `{}`.
`_fetch_fundamentals()` must return a dict where all ratio
values are `None`. Must not raise.

### test_fetch_fundamentals_yfinance_exception_returns_none_values
Mock `yf.Ticker` to raise `Exception("network error")`.
`_fetch_fundamentals()` must return a dict of `None` values.
Must not raise.

### test_build_user_prompt_none_values_formatted_as_na
Call `_build_user_prompt()` with a fundamentals dict where all
ratio values are `None`. The output string must contain `"N/A"`.
It must not contain the bare string `"None"`.

### test_earnings_flag_true_appears_in_prompt
Call `_build_user_prompt()` with `earnings_within_proximity=True`.
Assert the output contains `"earnings_within_proximity: True"`.

### test_all_ratios_appear_in_prompt
With valid fundamentals data, assert the prompt contains all of:
`trailing_pe`, `free_cashflow`, `revenue_growth`, `gross_margins`,
`debt_to_equity`.
