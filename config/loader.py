"""
loader.py — Config and prompt loader for the AI-assisted trading system.

Provides load_config() with LRU caching and load_prompt() for prompt file loading.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

CONFIG_PATH = Path(__file__).parent / "config.yaml"
PROMPTS_DIR = Path("prompts")


@lru_cache(maxsize=1)
def load_config() -> dict:
    """Load and cache the YAML configuration file.

    Returns the full config dict. Raises FileNotFoundError if config.yaml
    is missing (intentionally not caught — startup should fail loudly).
    """
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_prompt(agent_key: str) -> tuple[str, str]:
    """Load a prompt file for the given agent.

    Args:
        agent_key: Config key under ``prompts:``, e.g. ``"news_analyst"``.

    Returns:
        A ``(prompt_text, version_string)`` tuple.

    Raises:
        KeyError: If *agent_key* is not found in config ``prompts:`` section.
        FileNotFoundError: If the resolved prompt file does not exist.
    """
    cfg = load_config()
    try:
        version = cfg["prompts"][agent_key]
    except KeyError:
        log.error("Prompt key '%s' not found in config prompts section", agent_key)
        raise

    path = PROMPTS_DIR / f"{version}.txt"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        log.error("Prompt file not found: %s", path)
        raise

    return text, version


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    cfg = load_config()
    log.info("Config loaded — %d top-level keys", len(cfg))
    log.info("models.analyst = %s", cfg["models"]["analyst"])
    log.info("logging.db_path = %s", cfg["logging"]["db_path"])
    log.info("universe has %d tickers", len(cfg["universe"]["tickers"]))
    log.info("loader.py self-test passed")
