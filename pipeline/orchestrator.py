"""
orchestrator.py — Wires all agents and risk management into a single daily pipeline.

Execution order per ticker:
    1. Data snapshot (OHLCV + news)
    2. Three analysts (news, technical, fundamentals) in parallel-ready sequence
    3. Two researchers (bull, bear) synthesize analyst outputs
    4. Trader weighs both theses → BUY / SELL / HOLD
    4b. Hard vetoes (risk/vetoes.py) can block the trade outright
    5. Risk manager approves or rejects with position sizing
    6. Broker execution via execute_auto_trade (if approved and auto_trade is enabled)
"""

from __future__ import annotations

import logging
import math
import sys
from dataclasses import asdict
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import pandas as pd

from config.loader import load_config
from db.db import (
    get_open_positions,
    insert_agent_signal,
    insert_blocked_signal,
    insert_portfolio_snapshot,
    insert_researcher_output,
    insert_trader_decision,
)
from execution.executor import execute_auto_trade
from pipeline.pipeline import get_daily_snapshot, load_ohlcv, _filter_ohlcv_before
from risk.risk_manager import PortfolioState, RiskDecision, evaluate_trade, check_kill_switch
from risk.vetoes import check_vetoes

log = logging.getLogger(__name__)

_DEFAULT_PORTFOLIO = PortfolioState(
    total_value=100_000.0,
    cash=100_000.0,
    invested=0.0,
    peak_value=100_000.0,
    open_positions=0,
    kill_switch_active=False,
)


def _apply_filled_auto_trade_to_portfolio(
    portfolio: PortfolioState,
    *,
    decision: str,
    filled_price: float,
    shares: int,
) -> None:
    """Update in-memory portfolio after a confirmed fill (same-day sequential risk)."""
    cost = float(filled_price) * int(shares)
    if decision == "BUY":
        portfolio.cash -= cost
        portfolio.invested += cost
    elif decision == "SELL":
        portfolio.cash += cost
        portfolio.invested += cost


# ---------------------------------------------------------------------------
# Market regime
# ---------------------------------------------------------------------------


def compute_market_regime(trade_date: str) -> str:
    """Determine market regime from SPY SMA200 and VIX level.

    BULL:    SPY > SMA200 AND VIX < 20
    BEAR:    SPY < SMA200 AND VIX > 20
    NEUTRAL: everything else (or insufficient data)
    """
    spy_close = _get_latest_close("SPY", trade_date)
    spy_sma200 = _get_sma200("SPY", trade_date)

    if spy_close is None or spy_sma200 is None:
        log.info("Insufficient SPY data for regime — defaulting to NEUTRAL")
        return "NEUTRAL"

    vix_close = _get_latest_close("^VIX", trade_date)

    if spy_close > spy_sma200 and vix_close is not None and vix_close < 20:
        return "BULL"
    if spy_close < spy_sma200 and vix_close is not None and vix_close > 20:
        return "BEAR"

    return "NEUTRAL"


def _get_latest_close(ticker: str, trade_date: str) -> float | None:
    df = load_ohlcv(ticker)
    if df is None or df.empty:
        return None
    safe = _filter_ohlcv_before(df, trade_date)
    if safe.empty:
        return None
    val = float(safe["close"].iloc[-1])
    return val if not math.isnan(val) else None


def _get_sma200(ticker: str, trade_date: str) -> float | None:
    df = load_ohlcv(ticker)
    if df is None or df.empty:
        return None
    safe = _filter_ohlcv_before(df, trade_date)
    if len(safe) < 200:
        return None
    val = float(safe["close"].rolling(200).mean().iloc[-1])
    return val if not math.isnan(val) else None


# ---------------------------------------------------------------------------
# Single-ticker pipeline
# ---------------------------------------------------------------------------


def process_single_ticker(
    ticker: str,
    trade_date: str,
    snapshot: dict,
    regime: str,
    portfolio: PortfolioState,
    open_positions: list[dict],
    *,
    agents: dict | None = None,
    long_only: bool | None = None,
) -> dict:
    """Run the full agent chain for one ticker.

    Returns a result dict with keys: analysts, researchers, decision, risk, status.
    """
    if agents is None:
        agents = _create_agents()

    cfg = load_config()
    result: dict = {"ticker": ticker, "trade_date": trade_date, "status": "complete"}

    # --- Stage 1: Analysts ---------------------------------------------------

    news_output = agents["news"].analyze(
        ticker, trade_date,
        news_articles=snapshot.get("news"),
        market_regime=regime,
    )

    ohlcv_df = load_ohlcv(ticker)
    tech_output = agents["technical"].analyze(
        ticker, trade_date,
        ohlcv_df=ohlcv_df,
        market_regime=regime,
    )

    fund_output = agents["fundamentals"].analyze(
        ticker, trade_date,
        ohlcv_df=ohlcv_df,
        market_regime=regime,
    )

    analyst_outputs = {
        "news": asdict(news_output),
        "technical": asdict(tech_output),
        "fundamentals": asdict(fund_output),
    }
    result["analysts"] = analyst_outputs

    _log_analyst_signal(news_output, cfg)
    _log_analyst_signal(tech_output, cfg)
    _log_analyst_signal(fund_output, cfg)

    # --- Neutral signal gate -------------------------------------------------

    gate_enabled = cfg.get("pipeline", {}).get("neutral_signal_gate", False)
    all_neutral = (
        news_output.signal == 0
        and tech_output.signal == 0
        and fund_output.signal == 0
    )
    if gate_enabled and all_neutral:
        log.info(
            "Neutral gate: all 3 analysts returned signal=0 for %s — skipping researchers/trader",
            ticker,
        )
        result["decision"] = {
            "decision": "HOLD", "confidence": 0.0,
            "primary_reason": "All analyst signals neutral",
            "hold_days": 0, "reasoning": "Neutral signal gate activated",
            "ticker": ticker, "trade_date": trade_date,
        }
        result["risk"] = {"approved": False, "reason": "Neutral signal gate"}
        result["skipped_reason"] = "neutral_gate"
        result["trader_decision_id"] = None
        return result

    # --- Stage 2: Researchers ------------------------------------------------

    bull_output = agents["bull"].analyze(
        ticker, trade_date,
        analyst_outputs=analyst_outputs,
        market_regime=regime,
    )

    bear_output = agents["bear"].analyze(
        ticker, trade_date,
        analyst_outputs=analyst_outputs,
        market_regime=regime,
    )

    result["researchers"] = {
        "bull": asdict(bull_output),
        "bear": asdict(bear_output),
    }

    _log_researcher_output(bull_output, cfg)
    _log_researcher_output(bear_output, cfg)

    # --- Stage 3: Trader -----------------------------------------------------

    trader_output = agents["trader"].analyze(
        ticker, trade_date,
        bull_thesis=asdict(bull_output),
        bear_thesis=asdict(bear_output),
        market_regime=regime,
    )

    result["decision"] = asdict(trader_output)

    trader_decision_id = _log_trader_decision(
        trader_output, regime, bull_output.conviction, bear_output.conviction, cfg,
    )
    result["trader_decision_id"] = trader_decision_id

    # --- Stage 4: Risk check -------------------------------------------------

    entry_price = snapshot.get("ohlcv_today", {}).get("close")
    if entry_price is None or entry_price <= 0:
        result["risk"] = {"approved": False, "reason": "No valid entry price"}
        result["status"] = "skipped_no_price"
        return result

    winning_conviction = (
        bull_output.conviction if trader_output.decision == "BUY"
        else bear_output.conviction
    )

    # --- Stage 3b: Hard vetoes -------------------------------------------------
    # One strong red flag beats the averaged consensus. Runs only for trades that
    # could actually be placed (long_only SELLs are blocked and logged by
    # evaluate_trade). Deterministic — replays for free on cached backtests.

    _long_only = (
        long_only if long_only is not None
        else cfg.get("risk", {}).get("long_only", False)
    )
    tradable = trader_output.decision == "BUY" or (
        trader_output.decision == "SELL" and not _long_only
    )
    vetoes = []
    if tradable:
        vetoes = check_vetoes(
            trader_output.decision,
            analyst_outputs=analyst_outputs,
            regime=regime,
            ohlcv_rows=snapshot.get("ohlcv_20d"),
            cfg_vetoes=cfg.get("vetoes"),
        )
    if vetoes:
        codes = ",".join(sorted({v.code for v in vetoes}))
        details = "; ".join(v.detail for v in vetoes)
        log.info("VETO %s %s: %s", trader_output.decision, ticker, details)
        try:
            insert_blocked_signal(
                trade_date=trade_date,
                ticker=ticker,
                direction=trader_output.decision,
                conviction=float(winning_conviction),
                block_reason=f"veto:{codes}",
                trader_summary=f"{trader_output.primary_reason} | {details}",
                bull_conviction=float(bull_output.conviction),
                bear_conviction=float(bear_output.conviction),
                db_path=_agent_db_path(agents),
            )
        except Exception as exc:
            log.warning("Failed to log veto for %s: %s", ticker, exc)
        result["vetoes"] = [asdict(v) for v in vetoes]
        result["risk"] = asdict(RiskDecision(
            approved=False,
            rejection_reason=f"veto:{codes}",
            approved_shares=None,
            stop_price=None,
            notes=details,
        ))
        result["status"] = "vetoed"
        return result

    risk_result = evaluate_trade(
        decision_str=trader_output.decision,
        ticker=ticker,
        portfolio=portfolio,
        open_positions=open_positions,
        entry_price=entry_price,
        conviction=winning_conviction,
        long_only=long_only,
        trade_date=trade_date,
        trader_summary=trader_output.primary_reason,
        bull_conviction=float(bull_output.conviction),
        bear_conviction=float(bear_output.conviction),
    )

    result["risk"] = asdict(risk_result)

    # --- Stage 5: Execute (if approved) --------------------------------------
    # When auto_trade is on, place a real broker order via execute_auto_trade
    # (Alpaca paper/live per config); it persists open_trade + Telegram on success.

    if risk_result.approved and cfg["dashboard"]["auto_trade"]:
        exec_result = execute_auto_trade(
            ticker=ticker,
            direction=trader_output.decision,
            shares=risk_result.approved_shares,
            price=entry_price,
            conviction=winning_conviction,
            confidence=trader_output.confidence,
            primary_reason=trader_output.primary_reason or "",
            hold_days=trader_output.hold_days,
            trader_decision_id=trader_decision_id,
            stop_price=risk_result.stop_price,
        )
        result["trade_execution"] = {
            "success": exec_result.success,
            "order_id": exec_result.order_id,
            "filled_price": exec_result.filled_price,
            "shares": exec_result.shares,
            "error": exec_result.error,
        }
        if exec_result.success:
            log.info(
                "AUTO-TRADE executed: %s %s order_id=%s",
                trader_output.decision, ticker, exec_result.order_id,
            )
        else:
            log.warning(
                "AUTO-TRADE failed: %s %s — %s",
                trader_output.decision, ticker, exec_result.error,
            )

    return result


def _agent_db_path(agents: dict) -> Path | None:
    """DB the agents write to (backtest DB in backtest mode, else None = live DB)."""
    db_path = getattr(agents.get("trader"), "_db_path", None)
    return db_path if isinstance(db_path, (str, Path)) else None


# ---------------------------------------------------------------------------
# Full daily pipeline
# ---------------------------------------------------------------------------


def run_daily_pipeline(
    trade_date: str,
    *,
    portfolio: PortfolioState | None = None,
) -> dict:
    """Run the complete daily pipeline for all universe tickers.

    Args:
        trade_date: YYYY-MM-DD string.
        portfolio: Current portfolio state. Uses default paper portfolio if None.

    Returns:
        Dict with keys: regime, results (per-ticker), summary.
    """
    cfg = load_config()
    tickers = cfg["universe"]["tickers"]

    if portfolio is None:
        portfolio = _DEFAULT_PORTFOLIO

    if check_kill_switch(portfolio.total_value, portfolio.peak_value):
        portfolio.kill_switch_active = True
        log.critical("Kill switch active — aborting daily pipeline")
        return {"regime": "N/A", "results": {}, "summary": "Kill switch active"}

    regime = compute_market_regime(trade_date)
    log.info("Market regime for %s: %s", trade_date, regime)

    agents = _create_agents()
    open_pos = get_open_positions()
    results: dict[str, dict] = {}

    for ticker in tickers:
        try:
            snapshot = get_daily_snapshot(ticker, trade_date)
            result = process_single_ticker(
                ticker, trade_date, snapshot, regime, portfolio, open_pos,
                agents=agents,
            )
            results[ticker] = result

            decision = result.get("decision", {}).get("decision", "N/A")
            approved = result.get("risk", {}).get("approved", False)
            log.info(
                "%s: decision=%s, approved=%s",
                ticker, decision, approved,
            )
            te = result.get("trade_execution") or {}
            if (
                te.get("success")
                and te.get("filled_price") is not None
                and decision in ("BUY", "SELL")
                and te.get("shares") is not None
            ):
                _apply_filled_auto_trade_to_portfolio(
                    portfolio,
                    decision=decision,
                    filled_price=float(te["filled_price"]),
                    shares=int(te["shares"]),
                )
        except Exception as exc:
            log.error("Pipeline failed for %s on %s: %s", ticker, trade_date, exc)
            results[ticker] = {"status": "error", "error": str(exc)}

        open_pos = get_open_positions()
        portfolio.open_positions = len(open_pos)

    insert_portfolio_snapshot(
        total_value=portfolio.total_value,
        cash=portfolio.cash,
        invested=portfolio.invested,
        drawdown_pct=_drawdown_pct(portfolio),
        open_positions=portfolio.open_positions,
    )

    summary = _build_summary(results)
    log.info("Pipeline complete for %s: %s", trade_date, summary)

    return {"regime": regime, "results": results, "summary": summary}


# ---------------------------------------------------------------------------
# Agent factory
# ---------------------------------------------------------------------------


def _create_agents() -> dict:
    """Create one instance of each agent for reuse across tickers."""
    from agents.news_analyst import NewsAnalyst
    from agents.technical_analyst import TechnicalAnalyst
    from agents.fundamentals_analyst import FundamentalsAnalyst
    from agents.bull_researcher import BullResearcher
    from agents.bear_researcher import BearResearcher
    from agents.trader import Trader

    return {
        "news": NewsAnalyst(),
        "technical": TechnicalAnalyst(),
        "fundamentals": FundamentalsAnalyst(),
        "bull": BullResearcher(),
        "bear": BearResearcher(),
        "trader": Trader(),
    }


# ---------------------------------------------------------------------------
# DB logging helpers
# ---------------------------------------------------------------------------


def _log_analyst_signal(output, cfg: dict) -> int:
    """Log an AnalystOutput to the agent_signals table."""
    prompt_key = {
        "news": "news_analyst",
        "technical": "technical_analyst",
        "fundamentals": "fundamentals_analyst",
    }.get(output.agent, output.agent)
    version = cfg["prompts"].get(prompt_key, "unknown")

    return insert_agent_signal(
        agent=output.agent,
        ticker=output.ticker,
        trade_date=output.trade_date,
        signal=output.signal,
        confidence=output.confidence,
        summary=output.summary,
        key_fact=output.key_fact,
        reasoning=output.reasoning,
        prompt_version=version,
        agent_call_id=output.agent_call_id,
    )


def _log_researcher_output(output, cfg: dict) -> int:
    """Log a ResearcherOutput to the researcher_outputs table."""
    prompt_key = f"{output.side}_researcher"
    version = cfg["prompts"].get(prompt_key, "unknown")

    return insert_researcher_output(
        side=output.side,
        ticker=output.ticker,
        trade_date=output.trade_date,
        conviction=output.conviction,
        thesis=output.thesis,
        reasoning=output.reasoning,
        key_catalyst=output.key_catalyst,
        rebuttal=output.rebuttal,
        suggested_hold_days=output.suggested_hold_days,
        prompt_version=version,
        agent_call_id=output.agent_call_id,
    )


def _log_trader_decision(
    output, regime: str, bull_conviction: int, bear_conviction: int, cfg: dict,
) -> int:
    """Log a TraderDecision to the trader_decisions table."""
    version = cfg["prompts"].get("trader", "unknown")

    return insert_trader_decision(
        ticker=output.ticker,
        trade_date=output.trade_date,
        decision=output.decision,
        confidence=output.confidence,
        primary_reason=output.primary_reason,
        hold_days=output.hold_days,
        reasoning=output.reasoning,
        market_regime=regime,
        bull_conviction=bull_conviction,
        bear_conviction=bear_conviction,
        prompt_version=version,
        agent_call_id=output.agent_call_id,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _drawdown_pct(portfolio: PortfolioState) -> float:
    if portfolio.peak_value <= 0:
        return 0.0
    return (portfolio.total_value - portfolio.peak_value) / portfolio.peak_value


def _build_summary(results: dict[str, dict]) -> str:
    buys = sells = holds = errors = 0
    for r in results.values():
        decision = r.get("decision", {}).get("decision", "")
        if r.get("status") == "error":
            errors += 1
        elif decision == "BUY":
            buys += 1
        elif decision == "SELL":
            sells += 1
        else:
            holds += 1
    return f"BUY={buys}, SELL={sells}, HOLD={holds}, errors={errors}"


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    log.info("Orchestrator loaded successfully")

    regime = compute_market_regime("2024-03-15")
    log.info("Market regime test: %s", regime)
    assert regime in ("BULL", "BEAR", "NEUTRAL")

    portfolio = PortfolioState(
        total_value=100_000, cash=80_000, invested=20_000,
        peak_value=100_000, open_positions=1, kill_switch_active=False,
    )
    assert _drawdown_pct(portfolio) == 0.0

    portfolio_down = PortfolioState(
        total_value=90_000, cash=70_000, invested=20_000,
        peak_value=100_000, open_positions=1, kill_switch_active=False,
    )
    assert abs(_drawdown_pct(portfolio_down) - (-0.10)) < 0.001

    summary = _build_summary({
        "AAPL": {"decision": {"decision": "BUY"}, "status": "complete"},
        "MSFT": {"decision": {"decision": "HOLD"}, "status": "complete"},
        "GOOGL": {"status": "error", "error": "test"},
    })
    assert "BUY=1" in summary
    assert "HOLD=1" in summary
    assert "errors=1" in summary

    log.info("orchestrator.py self-test passed")
