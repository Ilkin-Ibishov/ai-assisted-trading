"""
test_orchestrator.py — Unit tests for the daily orchestration pipeline.

All external calls (Claude API, yfinance, Alpaca, DB) are mocked.
Uses mock agents that return pre-built data contracts.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from agents.base import AnalystOutput, ResearcherOutput, TraderDecision
from execution.base_broker import OrderResult
from risk.risk_manager import PortfolioState
from pipeline.orchestrator import (
    process_single_ticker,
    run_daily_pipeline,
)


# ---------------------------------------------------------------------------
# Mock agents
# ---------------------------------------------------------------------------


class _MockAnalyst:
    def __init__(self, agent_name: str, signal: int = 1, confidence: float = 0.75):
        self.agent_name = agent_name
        self.calls: list[dict] = []

        self._signal = signal
        self._confidence = confidence

    def analyze(self, ticker, trade_date, **kwargs):
        self.calls.append({"ticker": ticker, "trade_date": trade_date, **kwargs})
        return AnalystOutput(
            signal=self._signal, confidence=self._confidence,
            summary=f"{self.agent_name} summary",
            key_fact=f"{self.agent_name} key fact",
            reasoning=f"{self.agent_name} reasoning",
            agent=self.agent_name, ticker=ticker, trade_date=trade_date,
        )


class _MockResearcher:
    def __init__(self, side: str, conviction: int = 7):
        self.side = side
        self.calls: list[dict] = []
        self._conviction = conviction

    def analyze(self, ticker, trade_date, **kwargs):
        self.calls.append({"ticker": ticker, "trade_date": trade_date, **kwargs})
        return ResearcherOutput(
            side=self.side, reasoning=f"{self.side} reasoning",
            thesis=f"{self.side} thesis", conviction=self._conviction,
            key_catalyst=f"{self.side} catalyst", rebuttal=f"{self.side} rebuttal",
            suggested_hold_days=5, ticker=ticker, trade_date=trade_date,
        )


class _MockTrader:
    def __init__(self, decision: str = "BUY", confidence: float = 0.72):
        self.calls: list[dict] = []
        self._decision = decision
        self._confidence = confidence

    def analyze(self, ticker, trade_date, **kwargs):
        self.calls.append({"ticker": ticker, "trade_date": trade_date, **kwargs})
        return TraderDecision(
            decision=self._decision, confidence=self._confidence,
            primary_reason="Mock reason", hold_days=5,
            reasoning="Mock reasoning", ticker=ticker, trade_date=trade_date,
        )


def _make_mock_agents(**kwargs):
    return {
        "news": _MockAnalyst("news"),
        "technical": _MockAnalyst("technical"),
        "fundamentals": _MockAnalyst("fundamentals"),
        "bull": _MockResearcher("bull"),
        "bear": _MockResearcher("bear"),
        "trader": _MockTrader(**kwargs),
    }


def _make_snapshot(ticker: str = "AAPL", trade_date: str = "2024-03-15") -> dict:
    return {
        "ticker": ticker,
        "trade_date": trade_date,
        "ohlcv_today": {
            "date": "2024-03-14", "open": 172.0, "high": 174.0,
            "low": 171.0, "close": 173.0, "volume": 50_000_000,
        },
        "ohlcv_5d": [{"close": 170.0 + i} for i in range(5)],
        "ohlcv_20d": [{"close": 160.0 + i} for i in range(20)],
        "news": [{"headline": "Test news", "summary": "Summary"}],
    }


def _make_portfolio(**kwargs) -> PortfolioState:
    defaults = dict(
        total_value=100_000, cash=90_000, invested=10_000,
        peak_value=100_000, open_positions=0, kill_switch_active=False,
    )
    defaults.update(kwargs)
    return PortfolioState(**defaults)


_DB_PATCHES = [
    "pipeline.orchestrator.insert_agent_signal",
    "pipeline.orchestrator.insert_researcher_output",
    "pipeline.orchestrator.insert_trader_decision",
    "pipeline.orchestrator.execute_auto_trade",
    "pipeline.orchestrator.insert_portfolio_snapshot",
    "pipeline.orchestrator.get_open_positions",
    "pipeline.orchestrator.load_ohlcv",
]


def _patch_externals():
    """Return a dict of started mock patchers for all external calls."""
    patchers = {}
    mocks = {}
    for target in _DB_PATCHES:
        if target.endswith("execute_auto_trade"):
            ret = OrderResult(
                success=True, order_id="mock-order", filled_price=173.0,
                shares=10, error=None,
            )
            p = patch(target, return_value=ret)
        else:
            p = patch(target, return_value=1)
        mocks[target.split(".")[-1]] = p.start()
        patchers[target] = p
    mocks["get_open_positions"].return_value = []
    mocks["load_ohlcv"].return_value = None
    return patchers, mocks


def _stop_patches(patchers):
    for p in patchers.values():
        p.stop()


# ═══════════════════════════════════════════════════════════════
# Analyst outputs
# ═══════════════════════════════════════════════════════════════


def test_orchestrator_runs_all_three_analysts():
    agents = _make_mock_agents()
    patchers, _ = _patch_externals()
    try:
        result = process_single_ticker(
            "AAPL", "2024-03-15", _make_snapshot(), "NEUTRAL",
            _make_portfolio(), [], agents=agents,
        )
        assert "news" in result["analysts"]
        assert "technical" in result["analysts"]
        assert "fundamentals" in result["analysts"]
        assert len(agents["news"].calls) == 1
        assert len(agents["technical"].calls) == 1
        assert len(agents["fundamentals"].calls) == 1
    finally:
        _stop_patches(patchers)


# ═══════════════════════════════════════════════════════════════
# Researcher outputs
# ═══════════════════════════════════════════════════════════════


def test_orchestrator_runs_both_researchers():
    agents = _make_mock_agents()
    patchers, _ = _patch_externals()
    try:
        result = process_single_ticker(
            "AAPL", "2024-03-15", _make_snapshot(), "NEUTRAL",
            _make_portfolio(), [], agents=agents,
        )
        assert result["researchers"]["bull"]["side"] == "bull"
        assert result["researchers"]["bear"]["side"] == "bear"
        assert len(agents["bull"].calls) == 1
        assert len(agents["bear"].calls) == 1
    finally:
        _stop_patches(patchers)


# ═══════════════════════════════════════════════════════════════
# Regime propagation
# ═══════════════════════════════════════════════════════════════


def test_orchestrator_passes_regime_to_all_agents():
    agents = _make_mock_agents()
    patchers, _ = _patch_externals()
    try:
        process_single_ticker(
            "AAPL", "2024-03-15", _make_snapshot(), "BEAR",
            _make_portfolio(), [], agents=agents,
        )
        for name in ("news", "technical", "fundamentals"):
            assert agents[name].calls[0]["market_regime"] == "BEAR"
        for name in ("bull", "bear"):
            assert agents[name].calls[0]["market_regime"] == "BEAR"
        assert agents["trader"].calls[0]["market_regime"] == "BEAR"
    finally:
        _stop_patches(patchers)


# ═══════════════════════════════════════════════════════════════
# Graceful degradation
# ═══════════════════════════════════════════════════════════════


def test_orchestrator_skips_ticker_on_snapshot_failure():
    agents = _make_mock_agents()
    call_count = {"calls": 0}
    original_snapshot = _make_snapshot

    def _failing_snapshot(ticker, trade_date):
        call_count["calls"] += 1
        if ticker == "FAIL_TICKER":
            raise RuntimeError("Snapshot fetch failed")
        return original_snapshot(ticker, trade_date)

    with patch("pipeline.orchestrator._create_agents", return_value=agents), \
         patch("pipeline.orchestrator.get_daily_snapshot", side_effect=_failing_snapshot), \
         patch("pipeline.orchestrator.compute_market_regime", return_value="NEUTRAL"), \
         patch("pipeline.orchestrator.get_open_positions", return_value=[]), \
         patch("pipeline.orchestrator.insert_portfolio_snapshot"), \
         patch("pipeline.orchestrator.insert_agent_signal", return_value=1), \
         patch("pipeline.orchestrator.insert_researcher_output", return_value=1), \
         patch("pipeline.orchestrator.insert_trader_decision", return_value=1), \
         patch("pipeline.orchestrator.load_ohlcv", return_value=None), \
         patch("pipeline.orchestrator.load_config") as mock_cfg:

        mock_cfg.return_value = {
            "universe": {"tickers": ["AAPL", "FAIL_TICKER", "MSFT"]},
            "models": {"trader": "test"},
            "prompts": {"news_analyst": "v1", "technical_analyst": "v1",
                        "fundamentals_analyst": "v1", "bull_researcher": "v1",
                        "bear_researcher": "v1", "trader": "v1"},
            "dashboard": {"auto_trade": False},
        }

        portfolio = _make_portfolio()
        result = run_daily_pipeline("2024-03-15", portfolio=portfolio)

        assert result["results"]["FAIL_TICKER"]["status"] == "error"
        assert result["results"]["AAPL"]["status"] == "complete"
        assert result["results"]["MSFT"]["status"] == "complete"


# ═══════════════════════════════════════════════════════════════
# DB logging
# ═══════════════════════════════════════════════════════════════


def test_orchestrator_logs_all_decisions_to_db():
    agents = _make_mock_agents()
    patchers, mocks = _patch_externals()
    try:
        process_single_ticker(
            "AAPL", "2024-03-15", _make_snapshot(), "NEUTRAL",
            _make_portfolio(), [], agents=agents,
        )
        assert mocks["insert_agent_signal"].call_count == 3
        assert mocks["insert_researcher_output"].call_count == 2
        assert mocks["insert_trader_decision"].call_count == 1
    finally:
        _stop_patches(patchers)


# ═══════════════════════════════════════════════════════════════
# Kill switch
# ═══════════════════════════════════════════════════════════════


def test_orchestrator_respects_kill_switch():
    with patch("pipeline.orchestrator.check_kill_switch", return_value=True), \
         patch("pipeline.orchestrator.insert_portfolio_snapshot"):

        portfolio = _make_portfolio(total_value=80_000, peak_value=100_000)
        result = run_daily_pipeline("2024-03-15", portfolio=portfolio)

        assert "kill switch" in result["summary"].lower()
        assert result["results"] == {}


# ═══════════════════════════════════════════════════════════════
# All three analyst outputs present
# ═══════════════════════════════════════════════════════════════


def test_analyst_parallelism_produces_all_three_outputs():
    agents = _make_mock_agents()
    patchers, _ = _patch_externals()
    try:
        result = process_single_ticker(
            "AAPL", "2024-03-15", _make_snapshot(), "BULL",
            _make_portfolio(), [], agents=agents,
        )
        analysts = result["analysts"]
        assert len(analysts) == 3
        for key in ("news", "technical", "fundamentals"):
            assert analysts[key]["signal"] in (-1, 0, 1)
            assert 0.0 <= analysts[key]["confidence"] <= 1.0
    finally:
        _stop_patches(patchers)


# ═══════════════════════════════════════════════════════════════
# Neutral signal gate (FIX 4)
# ═══════════════════════════════════════════════════════════════


def _make_neutral_agents(**trader_kwargs):
    """Create mock agents where all 3 analysts return signal=0."""
    return {
        "news": _MockAnalyst("news", signal=0, confidence=0.3),
        "technical": _MockAnalyst("technical", signal=0, confidence=0.4),
        "fundamentals": _MockAnalyst("fundamentals", signal=0, confidence=0.2),
        "bull": _MockResearcher("bull"),
        "bear": _MockResearcher("bear"),
        "trader": _MockTrader(**trader_kwargs),
    }


def test_neutral_gate_skips_researchers_and_trader():
    """When all 3 analyst signals are 0 and gate is enabled, researchers and trader are NOT called."""
    agents = _make_neutral_agents()
    patchers, mocks = _patch_externals()
    try:
        with patch("pipeline.orchestrator.load_config") as mock_cfg:
            mock_cfg.return_value = {
                "pipeline": {"neutral_signal_gate": True},
                "prompts": {"news_analyst": "v1", "technical_analyst": "v1",
                            "fundamentals_analyst": "v1"},
                "dashboard": {"auto_trade": False},
            }
            result = process_single_ticker(
                "AAPL", "2024-03-15", _make_snapshot(), "NEUTRAL",
                _make_portfolio(), [], agents=agents,
            )
        assert result["decision"]["decision"] == "HOLD"
        assert result["skipped_reason"] == "neutral_gate"
        assert result["trader_decision_id"] is None
        assert len(agents["bull"].calls) == 0, "Bull researcher should not be called"
        assert len(agents["bear"].calls) == 0, "Bear researcher should not be called"
        assert len(agents["trader"].calls) == 0, "Trader should not be called"
    finally:
        _stop_patches(patchers)


def test_neutral_gate_passes_when_any_signal_nonzero():
    """If any analyst signal is non-zero, full pipeline runs even with gate enabled."""
    agents = {
        "news": _MockAnalyst("news", signal=0),
        "technical": _MockAnalyst("technical", signal=1),  # non-zero
        "fundamentals": _MockAnalyst("fundamentals", signal=0),
        "bull": _MockResearcher("bull"),
        "bear": _MockResearcher("bear"),
        "trader": _MockTrader(),
    }
    patchers, mocks = _patch_externals()
    try:
        with patch("pipeline.orchestrator.load_config") as mock_cfg:
            mock_cfg.return_value = {
                "pipeline": {"neutral_signal_gate": True},
                "prompts": {"news_analyst": "v1", "technical_analyst": "v1",
                            "fundamentals_analyst": "v1", "bull_researcher": "v1",
                            "bear_researcher": "v1", "trader": "v1"},
                "dashboard": {"auto_trade": False},
            }
            result = process_single_ticker(
                "AAPL", "2024-03-15", _make_snapshot(), "NEUTRAL",
                _make_portfolio(), [], agents=agents,
            )
        assert "skipped_reason" not in result
        assert len(agents["bull"].calls) == 1
        assert len(agents["bear"].calls) == 1
        assert len(agents["trader"].calls) == 1
    finally:
        _stop_patches(patchers)


def test_neutral_gate_disabled_by_config():
    """When gate is disabled, full pipeline runs even with all signals=0."""
    agents = _make_neutral_agents()
    patchers, mocks = _patch_externals()
    try:
        with patch("pipeline.orchestrator.load_config") as mock_cfg:
            mock_cfg.return_value = {
                "pipeline": {"neutral_signal_gate": False},
                "prompts": {"news_analyst": "v1", "technical_analyst": "v1",
                            "fundamentals_analyst": "v1", "bull_researcher": "v1",
                            "bear_researcher": "v1", "trader": "v1"},
                "dashboard": {"auto_trade": False},
            }
            result = process_single_ticker(
                "AAPL", "2024-03-15", _make_snapshot(), "NEUTRAL",
                _make_portfolio(), [], agents=agents,
            )
        assert "skipped_reason" not in result
        assert len(agents["bull"].calls) == 1
        assert len(agents["trader"].calls) == 1
    finally:
        _stop_patches(patchers)


def test_run_daily_pipeline_refreshes_open_positions_each_ticker():
    """Each ticker after the first sees positions reloaded from get_open_positions."""
    captured: list[list] = []

    def fake_process(ticker, trade_date, snapshot, regime, portfolio, open_pos, *, agents, long_only=None):
        captured.append(list(open_pos))
        return {
            "status": "complete",
            "decision": {"decision": "BUY"},
            "risk": {"approved": True, "approved_shares": 10},
            "trade_execution": {
                "success": True,
                "filled_price": 100.0,
                "shares": 10,
                "order_id": "ord-1",
                "error": None,
            },
        }

    aapl_row = {
        "ticker": "AAPL", "entry_price": 100.0, "shares": 10,
        "stop_price": 95.0, "trade_id": 1,
    }
    gop_sequence = [[], [aapl_row], [aapl_row]]

    with patch("pipeline.orchestrator.process_single_ticker", side_effect=fake_process), \
         patch("pipeline.orchestrator._create_agents", return_value={}), \
         patch("pipeline.orchestrator.compute_market_regime", return_value="NEUTRAL"), \
         patch("pipeline.orchestrator.get_daily_snapshot", return_value=_make_snapshot()), \
         patch("pipeline.orchestrator.get_open_positions", side_effect=gop_sequence) as mock_gop, \
         patch("pipeline.orchestrator.insert_portfolio_snapshot"), \
         patch("pipeline.orchestrator.load_config") as mock_cfg:

        mock_cfg.return_value = {
            "universe": {"tickers": ["AAPL", "MSFT"]},
            "models": {"trader": "test"},
            "prompts": {
                "news_analyst": "v1", "technical_analyst": "v1",
                "fundamentals_analyst": "v1", "bull_researcher": "v1",
                "bear_researcher": "v1", "trader": "v1",
            },
            "dashboard": {"auto_trade": True},
        }

        portfolio = PortfolioState(
            total_value=100_000.0, cash=100_000.0, invested=0.0,
            peak_value=100_000.0, open_positions=0, kill_switch_active=False,
        )
        run_daily_pipeline("2024-03-15", portfolio=portfolio)

    assert len(captured) == 2
    assert captured[0] == []
    assert len(captured[1]) == 1
    assert captured[1][0]["ticker"] == "AAPL"
    assert mock_gop.call_count == 3
    assert portfolio.invested == 2_000.0
    assert portfolio.cash == 98_000.0
