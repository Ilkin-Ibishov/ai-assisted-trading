"""
test_config.py — Unit tests for config/loader.py and config/config.yaml.

No fixtures or mocking needed — tests validate the real config and prompt files.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config, load_prompt

REQUIRED_TOP_LEVEL_KEYS = {
    "universe",
    "models",
    "prompts",
    "risk",
    "conviction_sizing",
    "data",
    "backtest",
    "performance_targets",
    "scheduler",
    "dashboard",
    "alerts",
    "logging",
}


def test_load_config_returns_dict_with_required_keys():
    cfg = load_config()
    assert isinstance(cfg, dict)
    missing = REQUIRED_TOP_LEVEL_KEYS - set(cfg.keys())
    assert not missing, f"Missing top-level config keys: {missing}"


def test_analyst_model_is_haiku():
    cfg = load_config()
    assert cfg["models"]["analyst"] == "claude-haiku-4-5-20251001"


def test_researcher_and_trader_model_is_sonnet():
    cfg = load_config()
    assert cfg["models"]["researcher"] == "claude-sonnet-4-6"
    assert cfg["models"]["trader"] == "claude-sonnet-4-6"


def test_all_prompt_keys_have_files_on_disk():
    cfg = load_config()
    prompts_dir = Path(_PROJECT_ROOT) / "prompts"
    for agent_key, version in cfg["prompts"].items():
        prompt_file = prompts_dir / f"{version}.txt"
        assert prompt_file.exists(), (
            f"Prompt file missing for {agent_key}: {prompt_file}"
        )


def test_risk_values_within_safe_bounds():
    risk = load_config()["risk"]

    assert 0.01 <= risk["stop_loss_pct"] <= 0.10
    assert 0.05 <= risk["kill_switch_drawdown"] <= 0.30
    assert 0.01 <= risk["max_position_pct"] <= 0.10
    assert 0.10 <= risk["max_portfolio_exposure"] <= 0.50


def test_load_prompt_returns_nonempty_tuple():
    text, version = load_prompt("news_analyst")
    assert isinstance(text, str) and len(text) > 0
    assert isinstance(version, str) and len(version) > 0


def test_load_prompt_unknown_key_raises():
    with pytest.raises(KeyError):
        load_prompt("nonexistent_agent")


def test_backtest_split_non_overlapping():
    bt = load_config()["backtest"]
    assert bt["train_end"] < bt["validate_start"]
    assert bt["validate_end"] < bt["test_start"]


def test_universe_has_20_tickers():
    cfg = load_config()
    assert len(cfg["universe"]["tickers"]) == 20
