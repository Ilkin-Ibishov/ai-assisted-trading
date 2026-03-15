# CONTEXT: Config System
# Load this module when working on: config/config.yaml, config loader,
# or any task that reads parameters, model names, or prompt versions.

## Principle
Every tuneable parameter lives in config/config.yaml.
Nothing is hardcoded in Python files except the path to config.yaml itself.
When a parameter changes, only config.yaml changes — no Python edits needed.

---

## Full config.yaml Schema (14 top-level sections)

```yaml
universe:
  tickers:
    - AAPL
    - MSFT
    - GOOGL
    - AMZN
    - NVDA
    - META
    - TSLA
    - JPM
    - V
    - UNH
    - XOM
    - LLY
    - JNJ
    - WMT
    - MA
    - PG
    - HD
    - MRK
    - AVGO
    - CVX

models:
  analyst:    claude-haiku-4-5-20251001
  researcher: claude-sonnet-4-6
  trader:     claude-sonnet-4-6

backtest_models:
  analyst:    gemini-2.5-flash
  researcher: gemini-2.5-flash
  trader:     gemini-2.5-flash

prompts:
  news_analyst:         news_analyst_v1
  technical_analyst:    technical_analyst_v2
  fundamentals_analyst: fundamentals_analyst_v1
  bull_researcher:      bull_researcher_v1
  bear_researcher:      bear_researcher_v1
  trader:               trader_v1

risk:
  max_position_pct:        0.05
  max_portfolio_exposure:  0.30
  stop_loss_pct:           0.04
  kill_switch_drawdown:    0.15
  earnings_proximity_days: 14
  earnings_size_reduction: 0.50
  min_conviction_to_trade: 5

conviction_sizing:
  high_threshold:   8
  high_pct:         0.04
  medium_threshold: 6
  medium_pct:       0.02
  low_pct:          0.01

data:
  news_articles_per_ticker: 10
  news_fallback_hours:      48
  ohlcv_short_window:       5
  ohlcv_long_window:        20
  max_article_words:        500

backtest:
  train_start:    "2018-01-01"
  train_end:      "2021-12-31"
  validate_start: "2022-01-01"
  validate_end:   "2023-12-31"
  test_start:     "2024-01-01"
  test_end:       "2024-12-31"
  commission:     0.005

performance_targets:
  min_sharpe:     1.0
  max_drawdown:  -0.15
  min_win_rate:   0.52

scheduler:
  run_time_et:  "09:20"
  timezone:     "America/New_York"
  health_check_time_et: "09:15"

dashboard:
  host:       "127.0.0.1"
  port:       8000
  auto_trade: false

alerts:
  max_daily_api_cost_usd: 5.00
  low_win_rate_threshold: 0.48
  low_win_rate_window:    20

execution:
  broker: alpaca
  order_type: market
  approval_window_minutes: 30
  paper: true

logging:
  db_path:      "db/trading.db"
  log_dir:      "logs"
  level:        "INFO"
```

---

## Config Loader Pattern (config/loader.py)

```python
from functools import lru_cache
from pathlib import Path
import yaml

CONFIG_PATH = Path(__file__).parent / "config.yaml"

@lru_cache(maxsize=1)
def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)

# Usage anywhere in the codebase:
from config.loader import load_config
cfg = load_config()
model = cfg["models"]["analyst"]
stop_loss = cfg["risk"]["stop_loss_pct"]
```

## Model Selection Pattern (agents/base.py)
```python
def _get_model(self, role: str) -> str:
    cfg = load_config()
    if self._backtest_mode:
        return cfg["backtest_models"][role]
    return cfg["models"][role]
```
- `_backtest_mode=True` → reads `backtest_models` (Gemini)
- `_backtest_mode=False` (default) → reads `models` (Claude)

## Prompt Loader Pattern (config/loader.py — same file)

```python
def load_prompt(agent_key: str) -> tuple[str, str]:
    """
    Returns (prompt_text, version_string).
    agent_key: e.g. "news_analyst", "bull_researcher"
    """
    cfg = load_config()
    version = cfg["prompts"][agent_key]
    path = PROMPTS_DIR / f"{version}.txt"
    return path.read_text(encoding="utf-8"), version
```

## Rules for Adding New Config Keys
1. Add to config.yaml with a sensible default
2. Add to this context module schema above
3. Never read config keys by hardcoded string in two different places —
   define a helper function in loader.py if a key is read frequently
4. Never set a config value in an .env file — .env is for secrets (API keys) only
5. Model strings are ALWAYS read from config — never hardcode `"claude-..."` or
   `"gemini-..."` in agent code
