# Researcher Tests — tests/test_researchers.py

Mock `_call_llm` for all tests. Never call the Claude API.

Depends on: `conftest.py` (no specific fixtures — mocked inputs)
Source under test: `agents/bull_researcher.py`, `agents/bear_researcher.py`
Mocking: `_call_llm`

## Tests (11)

### test_bull_researcher_output_side_is_bull
`BullResearcher.analyze()` returns `ResearcherOutput` with `side == "bull"`.

### test_bear_researcher_output_side_is_bear
`BearResearcher.analyze()` returns `ResearcherOutput` with `side == "bear"`.

### test_conviction_clamped_above_10
Mock LLM returning `conviction=15`. Output conviction must be `10`.

### test_conviction_clamped_below_1
Mock LLM returning `conviction=-3`. Output conviction must be `1`.

### test_hold_days_clamped_below_3
Mock LLM returning `suggested_hold_days=0`. Output must be `3`.

### test_hold_days_clamped_above_10
Mock LLM returning `suggested_hold_days=20`. Output must be `10`.

### test_bear_researcher_maps_bull_rebuttal_to_rebuttal_field
`BearResearcher` LLM response JSON contains key `"bull_rebuttal"`.
Assert it is stored in `output.rebuttal`.

### test_bull_researcher_maps_bear_rebuttal_to_rebuttal_field
`BullResearcher` LLM response JSON contains key `"bear_rebuttal"`.
Assert it is stored in `output.rebuttal`.

### test_reasoning_stored_at_full_length
Mock LLM returning a reasoning string of exactly 2000 chars.
Assert `output.reasoning` has length 2000 — never truncated.

### test_invalid_json_does_not_raise
Mock `_call_llm` to return `"this is not valid json at all"`.
The agent must not raise. It must return a `ResearcherOutput`
with `conviction=1` or a clearly degraded fallback — never crash.

### test_missing_conviction_key_does_not_raise
Mock LLM returning valid JSON but with the conviction key
omitted entirely. Must not raise — must return a safe default.
