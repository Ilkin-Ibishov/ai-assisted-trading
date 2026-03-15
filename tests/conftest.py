"""
conftest.py — Shared pytest fixtures for the AI-assisted trading test suite.

Fixtures:
    tmp_db          Fresh SQLite database in a temp directory
    sample_snapshot AAPL snapshot dict for trade_date 2024-03-15
    sample_news     3 pre-market news articles for AAPL on 2024-03-15
    sample_ohlcv_df 60-row OHLCV DataFrame ending 2024-03-14
    mock_llm_response  Factory that builds LLMResponse objects for mocking _call_llm
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.base import LLMResponse
from db.db import init_db

_FIXTURES_DIR = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# tmp_db — isolated database for every test
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_db(tmp_path: Path) -> Path:
    """Initialise a fresh SQLite database in *tmp_path* and return the db file path."""
    db_path = tmp_path / "test_trading.db"
    init_db(db_path)
    return db_path


# ---------------------------------------------------------------------------
# sample_snapshot — AAPL snapshot for trade_date 2024-03-15
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_snapshot() -> dict:
    """Load the canonical AAPL snapshot from the fixture JSON file."""
    path = _FIXTURES_DIR / "sample_snapshot.json"
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# sample_news — 3 articles before 09:30 ET on 2024-03-15
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_news() -> list[dict]:
    """Load 3 pre-market news articles from the fixture JSON file."""
    path = _FIXTURES_DIR / "sample_news.json"
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# sample_ohlcv_df — 60-row DataFrame with realistic prices
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_ohlcv_df() -> pd.DataFrame:
    """Generate a 60-row OHLCV DataFrame with realistic AAPL-range prices.

    Latest row is dated 2024-03-14 (one day before trade_date 2024-03-15).
    Prices start around 165 and trend to ~173 with daily noise, ensuring
    SMA50 and RSI-14 produce real numbers (not NaN).
    """
    rng = np.random.default_rng(seed=42)

    end_date = pd.Timestamp("2024-03-14")
    dates = pd.bdate_range(end=end_date, periods=60)

    base_price = 165.0
    trend = np.linspace(0, 8, 60)
    noise = rng.normal(0, 1.2, 60).cumsum() * 0.3
    close_prices = base_price + trend + noise
    close_prices = np.clip(close_prices, 155.0, 195.0)

    daily_range = rng.uniform(1.0, 3.5, 60)
    high_prices = close_prices + daily_range * rng.uniform(0.3, 0.7, 60)
    low_prices = close_prices - daily_range * rng.uniform(0.3, 0.7, 60)
    open_prices = low_prices + (high_prices - low_prices) * rng.uniform(0.2, 0.8, 60)
    volumes = rng.integers(30_000_000, 70_000_000, 60)

    df = pd.DataFrame(
        {
            "open": np.round(open_prices, 2),
            "high": np.round(high_prices, 2),
            "low": np.round(low_prices, 2),
            "close": np.round(close_prices, 2),
            "volume": volumes,
        },
        index=dates,
    )
    return df


# ---------------------------------------------------------------------------
# mock_llm_response — factory for building LLMResponse mocks
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_llm_response():
    """Factory fixture: call with a JSON string to get an LLMResponse object.

    Usage in agent tests::

        def test_something(mock_llm_response):
            fake_response = mock_llm_response('{"signal": 1, "confidence": 0.8, ...}')
            with patch.object(agent, "_call_llm", return_value=fake_response):
                result = agent.analyze(...)
    """
    def _factory(json_str: str) -> LLMResponse:
        return LLMResponse(
            raw_text=json_str,
            input_tokens=100,
            output_tokens=50,
            latency_ms=150,
            cost_usd=0.001,
            agent_call_id=1,
        )
    return _factory
