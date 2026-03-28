# CONTEXT: Config System
# Load this module when working on: config/config.yaml, config loader,
# or any task that reads parameters, model names, or prompt versions.

## Principle
Every tuneable parameter lives in config/config.yaml.
Nothing is hardcoded in Python files except the path to config.yaml itself.
When a parameter changes, only config.yaml changes — no Python edits needed.

---

## Config Schema Reference
Canonical source: `config/config.yaml` (read it directly — it is well-commented).
16 top-level sections: `universe`, `models`, `backtest_models`, `prompts`, `risk`,
`conviction_sizing`, `data`, `pipeline`, `backtest`, `performance_targets`,
`scheduler`, `dashboard`, `alerts`, `telegram`, `execution`, `logging`.

### execution (Alpaca fill polling)
- `order_fill_poll_timeout_sec` — max seconds after `submit_order` to poll `get_order_by_id` for `FILLED` (default 30).
- `order_fill_poll_interval_sec` — sleep between polls (default 0.25).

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

## Environment Variable Overrides (Railway / Docker deployment)

Several paths support env var overrides for containerized deployment.
Env vars take precedence over config.yaml values.

| Env var | Used by | Default (from config/CWD) |
|---------|---------|--------------------------|
| `DB_PATH` | `db/db.py`, `evaluation/baseline_eval.py`, `evaluation/trader_eval.py` | `db/trading.db` |
| `LOG_DIR` | `utils/json_logger.py`, `dashboard/main.py` (log viewer) | `logs` (from config `logging.log_dir`) |
| `DATA_DIR` | `pipeline/pipeline.py`, `agents/fundamentals_analyst.py` | `data` |
| `DISABLE_SCHEDULER` | `dashboard/main.py` (startup event) | not set (scheduler starts) |

**Important:** `load_config()` uses `@lru_cache` — config is frozen after first call.
Env var overrides are read directly via `os.environ.get()` in each module, NOT through the config loader.

**Secrets (not path overrides):** `ALPACA_API_KEY` / `ALPACA_SECRET_KEY` — broker (paper orders). `FINNHUB_API_KEY` — company news when `data.news_provider` is `finnhub`; it does **not** replace Alpaca for execution.

## Rules for Adding New Config Keys
1. Add to `config/config.yaml` with a sensible default
2. Never read config keys by hardcoded string in two different places —
   define a helper function in loader.py if a key is read frequently
3. Never set a config value in an .env file — .env is for secrets (API keys) only
4. Model strings are ALWAYS read from config — never hardcode `"claude-..."` or
   `"gemini-..."` in agent code
