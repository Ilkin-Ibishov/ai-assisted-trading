"""
llm_cache.py — Deterministic LLM response cache for cost-free backtest replays.

Provides cache key computation (including prompt file content hash for
automatic invalidation on prompt edits) and a cost estimator for planning
backtest runs.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import pandas as pd

from config.loader import load_config

log = logging.getLogger(__name__)

PROMPTS_DIR = Path("prompts")

_COST_PER_CALL: dict[str, float] = {
    "analyst": 0.001,
    "researcher": 0.015,
    "trader": 0.015,
}

# Average tokens per agent role (used for Gemini cost estimation)
_AVG_INPUT_TOKENS: dict[str, int] = {
    "analyst": 800,
    "researcher": 1500,
    "trader": 1500,
}
_AVG_OUTPUT_TOKENS: dict[str, int] = {
    "analyst": 400,
    "researcher": 800,
    "trader": 600,
}

_AGENT_ROLES: dict[str, str] = {
    "news_analyst": "analyst",
    "technical_analyst": "analyst",
    "fundamentals_analyst": "analyst",
    "bull_researcher": "researcher",
    "bear_researcher": "researcher",
    "trader": "trader",
}


def compute_cache_key(
    agent: str,
    prompt_version: str,
    ticker: str,
    trade_date: str,
    user_prompt: str,
) -> str:
    """Return a deterministic SHA-256 hex key for an LLM call.

    The key includes a hash of the actual prompt file content so that
    editing a prompt file automatically invalidates cached responses,
    even if the version string is unchanged.
    """
    prompt_content_hash = _hash_prompt_content(prompt_version)

    user_prompt_hash = hashlib.sha256(
        user_prompt[:500].encode("utf-8"),
    ).hexdigest()

    composite = "|".join([
        agent,
        prompt_version,
        prompt_content_hash,
        ticker,
        trade_date,
        user_prompt_hash,
    ])
    return hashlib.sha256(composite.encode("utf-8")).hexdigest()


def _hash_prompt_content(prompt_version: str) -> str:
    """Return SHA-256 hex digest of the prompt file content.

    Falls back to hashing the version string itself if the file
    cannot be read, and logs a WARNING.
    """
    path = PROMPTS_DIR / f"{prompt_version}.txt"
    try:
        content = path.read_text(encoding="utf-8")
        return hashlib.sha256(content.encode("utf-8")).hexdigest()
    except OSError:
        log.warning(
            "Prompt file %s not found — using version string as cache key fallback",
            path,
        )
        return hashlib.sha256(prompt_version.encode("utf-8")).hexdigest()


def estimate_backtest_cost(
    split: str,
    tickers: list[str] | None = None,
    *,
    start_override: str | None = None,
    end_override: str | None = None,
) -> dict:
    """Estimate the API cost for a backtest run, accounting for cached responses.

    Args:
        split: Which config date range — "train", "validate", or "test".
        tickers: Optional subset of tickers.
        start_override: Override the split's start date (YYYY-MM-DD).
        end_override: Override the split's end date (YYYY-MM-DD).

    Returns a dict with trading_days, tickers, total/cached/uncached
    combination counts, estimated cost, and estimated runtime.
    """
    from db.db import estimate_cost as _estimate_cost

    cfg = load_config()
    bt = cfg["backtest"]

    splits = {
        "train": (bt["train_start"], bt["train_end"]),
        "validate": (bt["validate_start"], bt["validate_end"]),
        "test": (bt["test_start"], bt["test_end"]),
    }
    if split not in splits:
        raise ValueError(f"Unknown split '{split}'. Use 'train', 'validate', or 'test'.")

    start, end = splits[split]
    if start_override:
        start = start_override
    if end_override:
        end = end_override

    trading_days = len(pd.bdate_range(start, end))

    if tickers is None:
        tickers = cfg["universe"]["tickers"]

    agents_per_ticker = 6
    total_combinations = trading_days * len(tickers) * agents_per_ticker

    cached_count = _count_cached_combinations(tickers, start, end)
    uncached = max(0, total_combinations - cached_count)

    # --- Compute cost using backtest_models (Gemini) pricing ---
    bt_models = cfg["backtest_models"]
    analyst_model = bt_models["analyst"]
    researcher_model = bt_models["researcher"]
    trader_model = bt_models["trader"]

    cost_per_ticker_day = (
        3 * _estimate_cost(analyst_model, _AVG_INPUT_TOKENS["analyst"], _AVG_OUTPUT_TOKENS["analyst"])
        + 2 * _estimate_cost(researcher_model, _AVG_INPUT_TOKENS["researcher"], _AVG_OUTPUT_TOKENS["researcher"])
        + 1 * _estimate_cost(trader_model, _AVG_INPUT_TOKENS["trader"], _AVG_OUTPUT_TOKENS["trader"])
    )
    estimated_cost = (uncached / agents_per_ticker) * cost_per_ticker_day

    # Gemini free-tier note
    is_gemini_free = all(
        m.startswith("gemini-") for m in [analyst_model, researcher_model, trader_model]
    )
    free_tier_note = (
        "Gemini free tier cost = $0.00"
        if is_gemini_free else None
    )

    seconds_per_call = 2.5
    estimated_minutes = (uncached * seconds_per_call) / 60

    return {
        "split": split,
        "start_date": start,
        "end_date": end,
        "trading_days": trading_days,
        "tickers": len(tickers),
        "total_combinations": total_combinations,
        "cached_combinations": cached_count,
        "uncached_combinations": uncached,
        "estimated_cost_usd": round(estimated_cost, 2),
        "estimated_minutes": round(estimated_minutes, 1),
        "free_tier_note": free_tier_note,
        "backtest_models": {
            "analyst": analyst_model,
            "researcher": researcher_model,
            "trader": trader_model,
        },
    }


def _count_cached_combinations(
    tickers: list[str],
    start: str,
    end: str,
) -> int:
    """Count how many agent/ticker/date rows already exist in the cache."""
    try:
        from db.db import _connect
        conn = _connect()
        row = conn.execute(
            """SELECT COUNT(*) AS cnt FROM llm_response_cache
               WHERE ticker IN ({})
               AND trade_date >= ? AND trade_date <= ?""".format(
                ",".join("?" for _ in tickers)
            ),
            (*tickers, start, end),
        ).fetchone()
        conn.close()
        return row["cnt"] if row else 0
    except Exception:
        return 0
