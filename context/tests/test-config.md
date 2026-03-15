# Config Tests — tests/test_config.py

Depends on: None (no fixtures needed)
Source under test: `config/loader.py`, `config/config.yaml`
Mocking: None required

## Tests (8)

### test_load_config_returns_dict_with_required_keys
`load_config()` returns a dict containing all top-level keys:
`universe`, `models`, `prompts`, `risk`, `conviction_sizing`, `data`,
`backtest`, `performance_targets`, `scheduler`, `dashboard`, `alerts`,
`logging`.

### test_analyst_model_is_haiku
`cfg["models"]["analyst"] == "claude-haiku-4-5-20251001"`

### test_researcher_and_trader_model_is_sonnet
`cfg["models"]["researcher"] == "claude-sonnet-4-6"` and
`cfg["models"]["trader"] == "claude-sonnet-4-6"`

### test_all_prompt_keys_have_files_on_disk
For every value in `cfg["prompts"]`, assert that
`prompts/{value}.txt` exists on disk. Fails immediately if a prompt
file is missing or misnamed.

### test_risk_values_within_safe_bounds
- `stop_loss_pct` between 0.01 and 0.10
- `kill_switch_drawdown` between 0.05 and 0.30
- `max_position_pct` between 0.01 and 0.10
- `max_portfolio_exposure` between 0.10 and 0.50

### test_load_prompt_returns_nonempty_tuple
`load_prompt("news_analyst")` returns `(str, str)`, both non-empty.

### test_load_prompt_unknown_key_raises
`load_prompt("nonexistent_agent")` raises an exception —
must never return `None` silently.

### test_backtest_split_non_overlapping
`train_end < validate_start` and `validate_end < test_start`.
Parse all four values as date strings and compare.

### test_universe_has_20_tickers
`len(cfg["universe"]["tickers"]) == 20`
