"""
risk_manager.py — Pure Python risk management for the AI-assisted trading system.

Contains position sizing, trade approval, stop-loss monitoring, and kill switch
logic. ZERO LLM calls — all decisions are hard rules from config.yaml.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

try:
    import talib as _talib
    _TALIB_AVAILABLE = True
except ImportError:
    _TALIB_AVAILABLE = False

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config
from db.db import insert_blocked_signal

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Sector lookup cache (session-scoped — sectors don't change intraday)
# ---------------------------------------------------------------------------

_SECTOR_CACHE: dict[str, str | None] = {}


def _get_sector(ticker: str) -> str | None:
    """Return the GICS sector string for *ticker* via yfinance, or None on failure.

    Results are cached for the lifetime of the process (sectors are stable
    intraday). On any failure, returns None so the caller can fail open.
    """
    if ticker in _SECTOR_CACHE:
        return _SECTOR_CACHE[ticker]
    try:
        import yfinance as yf
        info = yf.Ticker(ticker).info
        sector: str | None = info.get("sector") or None
        _SECTOR_CACHE[ticker] = sector
        return sector
    except Exception as exc:
        log.warning("Sector lookup failed for %s: %s — allowing trade", ticker, exc)
        _SECTOR_CACHE[ticker] = None
        return None


# ---------------------------------------------------------------------------
# Data contracts
# ---------------------------------------------------------------------------


@dataclass
class PortfolioState:
    """Snapshot of current portfolio for risk calculations."""

    total_value: float
    cash: float
    invested: float
    peak_value: float
    open_positions: int
    kill_switch_active: bool


@dataclass
class RiskDecision:
    """Result of evaluate_trade — either approved with sizing or rejected."""

    approved: bool
    rejection_reason: str | None
    approved_shares: int | None
    stop_price: float | None
    notes: str


# ---------------------------------------------------------------------------
# Position sizing
# ---------------------------------------------------------------------------


def position_pct(conviction: int) -> float:
    """Return the portfolio allocation percentage for a given conviction level.

    Uses thresholds from config.yaml conviction_sizing section.
    """
    cfg = load_config()
    sizing = cfg["conviction_sizing"]

    if conviction >= sizing["high_threshold"]:
        return sizing["high_pct"]
    if conviction >= sizing["medium_threshold"]:
        return sizing["medium_pct"]
    return sizing["low_pct"]


def calculate_shares(
    conviction: int,
    portfolio_value: float,
    price: float,
    *,
    earnings_near: bool = False,
) -> int:
    """Calculate the number of shares to buy/sell based on conviction and portfolio size.

    Reduces position size by the earnings reduction factor when earnings are near.
    Always returns at least 1 share.
    """
    cfg = load_config()
    base_pct = position_pct(conviction)

    if earnings_near:
        base_pct *= cfg["risk"]["earnings_size_reduction"]

    max_pct = cfg["risk"]["max_position_pct"]
    base_pct = min(base_pct, max_pct)

    dollar_size = portfolio_value * base_pct
    if price <= 0:
        log.warning("Invalid price %.2f — returning 1 share", price)
        return 1
    return max(1, int(dollar_size / price))


# ---------------------------------------------------------------------------
# ATR-based stop-loss calculation
# ---------------------------------------------------------------------------


def calculate_stop_price(
    entry_price: float,
    ticker: str,
    trade_date: str,
    direction: str,
    *,
    ohlcv_df: pd.DataFrame | None = None,
) -> float | None:
    """Compute ATR-based stop-loss price, clamped to [min_pct, max_pct] of entry.

    Uses ATR14 × atr_stop_multiplier from config. For BUY, stop is below entry;
    for SELL (short), stop is above entry. Returns None when ATR cannot be computed
    — the caller should fall back to the fixed stop_loss_pct.

    Args:
        entry_price: Trade entry price.
        ticker: Ticker symbol, used to load OHLCV when ohlcv_df is None.
        trade_date: YYYY-MM-DD — OHLCV is filtered strictly before this date.
        direction: "BUY" or "SELL".
        ohlcv_df: Optional pre-loaded DataFrame (used in tests to avoid file I/O).

    Returns:
        Clamped stop price, or None if ATR cannot be computed.
    """
    cfg = load_config()
    risk = cfg["risk"]

    if not risk.get("atr_stop_enabled", False):
        return None

    if not _TALIB_AVAILABLE:
        log.warning("TA-Lib not available — ATR stop unavailable for %s", ticker)
        return None

    if ohlcv_df is None:
        from pipeline.pipeline import load_ohlcv, _filter_ohlcv_before
        raw_df = load_ohlcv(ticker)
        if raw_df is None or raw_df.empty:
            log.warning("No OHLCV data for ATR stop on %s — using fixed pct", ticker)
            return None
        df = _filter_ohlcv_before(raw_df, trade_date)
    else:
        from pipeline.pipeline import _filter_ohlcv_before
        df = _filter_ohlcv_before(ohlcv_df, trade_date)

    if len(df) < 14:
        log.warning(
            "Insufficient OHLCV rows (%d < 14) for ATR on %s — using fixed pct",
            len(df), ticker,
        )
        return None

    try:
        high  = df["high"].values.astype(float)
        low   = df["low"].values.astype(float)
        close = df["close"].values.astype(float)
        atr_series = _talib.ATR(high, low, close, timeperiod=14)
        atr14 = float(atr_series[-1])
        if atr14 != atr14 or atr14 <= 0:  # NaN check (NaN != NaN) or zero
            log.warning("ATR14=%.4f is invalid for %s — using fixed pct", atr14, ticker)
            return None
    except Exception as exc:
        log.warning("ATR computation failed for %s: %s — using fixed pct", ticker, exc)
        return None

    mult    = float(risk.get("atr_stop_multiplier", 2.5))
    min_pct = float(risk.get("atr_stop_min_pct", 0.03))
    max_pct = float(risk.get("atr_stop_max_pct", 0.10))

    if direction == "BUY":
        atr_stop = entry_price - mult * atr14
        min_stop = entry_price * (1 - min_pct)  # 3% below — floor (closest stop)
        max_stop = entry_price * (1 - max_pct)  # 10% below — ceiling (farthest stop)
        stop = max(max_stop, min(min_stop, atr_stop))
    else:  # SELL / short
        atr_stop = entry_price + mult * atr14
        min_stop = entry_price * (1 + min_pct)
        max_stop = entry_price * (1 + max_pct)
        stop = min(max_stop, max(min_stop, atr_stop))

    log.info(
        "ATR stop %s %s: entry=%.2f ATR14=%.4f atr_stop=%.2f final=%.2f",
        direction, ticker, entry_price, atr14, atr_stop, stop,
    )
    return round(stop, 2)


# ---------------------------------------------------------------------------
# Trade approval
# ---------------------------------------------------------------------------


def evaluate_trade(
    decision_str: str,
    ticker: str,
    portfolio: PortfolioState,
    open_positions: list[dict],
    entry_price: float,
    conviction: int,
    *,
    earnings_near: bool = False,
    long_only: bool | None = None,
    trade_date: str | None = None,
    trader_summary: str | None = None,
    bull_conviction: float | None = None,
    bear_conviction: float | None = None,
) -> RiskDecision:
    """Run all risk checks and return an approval or rejection.

    Checks (in order):
        1. Kill switch active?
        2. Decision is HOLD? (no trade needed)
        3. Long-only mode blocks SELL (no short selling)? → logs to blocked_signals
        4. Conviction too low?
        5. Already holding this ticker?
        6. Sector concentration limit exceeded?
        7. Max portfolio exposure would be breached?
        8. Position size calculation → approve

    Args:
        trader_summary: Trader agent primary_reason, stored in blocked_signals.
        bull_conviction: Bull researcher conviction score, stored in blocked_signals.
        bear_conviction: Bear researcher conviction score, stored in blocked_signals.
    """
    cfg = load_config()
    risk = cfg["risk"]

    if portfolio.kill_switch_active:
        return RiskDecision(
            approved=False,
            rejection_reason="Kill switch is active — all trading halted",
            approved_shares=None,
            stop_price=None,
            notes="Reset kill switch manually before resuming trades",
        )

    if decision_str == "HOLD":
        return RiskDecision(
            approved=False,
            rejection_reason="Trader decision is HOLD — no trade required",
            approved_shares=None,
            stop_price=None,
            notes="",
        )

    _long_only = long_only if long_only is not None else risk.get("long_only", False)
    if _long_only and decision_str == "SELL":
        # Log the blocked signal before rejecting — SELL decisions carry real signal
        # quality data and must not be silently discarded.
        if trade_date is not None:
            try:
                insert_blocked_signal(
                    trade_date=trade_date,
                    ticker=ticker,
                    direction=decision_str,
                    conviction=float(conviction),
                    block_reason="long_only",
                    trader_summary=trader_summary,
                    bull_conviction=bull_conviction,
                    bear_conviction=bear_conviction,
                )
            except Exception as exc:
                log.warning("Failed to log blocked signal for %s: %s", ticker, exc)
        return RiskDecision(
            approved=False,
            rejection_reason="long_only: no short selling",
            approved_shares=None,
            stop_price=None,
            notes="Set risk.long_only=false in config to enable short positions",
        )

    min_conviction = risk["min_conviction_to_trade"]
    if conviction < min_conviction:
        return RiskDecision(
            approved=False,
            rejection_reason=f"Conviction {conviction} below minimum {min_conviction}",
            approved_shares=None,
            stop_price=None,
            notes=f"Requires conviction >= {min_conviction} to trade",
        )

    held_tickers = {p["ticker"] for p in open_positions}
    if ticker in held_tickers:
        return RiskDecision(
            approved=False,
            rejection_reason=f"Already holding {ticker}",
            approved_shares=None,
            stop_price=None,
            notes="Close existing position before opening a new one",
        )

    # Sector concentration check
    max_per_sector = risk.get("max_positions_per_sector")
    if max_per_sector is not None and open_positions:
        new_sector = _get_sector(ticker)
        if new_sector is not None:
            for pos in open_positions:
                pos_sector = _get_sector(pos["ticker"])
                if pos_sector == new_sector:
                    return RiskDecision(
                        approved=False,
                        rejection_reason=(
                            f"Sector concentration limit: already have open position "
                            f"in {new_sector}"
                        ),
                        approved_shares=None,
                        stop_price=None,
                        notes=(
                            f"{pos['ticker']} is also in {new_sector} — "
                            f"max {max_per_sector} position(s) per sector"
                        ),
                    )

    shares = calculate_shares(
        conviction, portfolio.total_value, entry_price,
        earnings_near=earnings_near,
    )
    new_position_value = shares * entry_price

    max_exposure = risk["max_portfolio_exposure"]
    projected_invested = portfolio.invested + new_position_value
    if portfolio.total_value > 0:
        projected_exposure = projected_invested / portfolio.total_value
    else:
        projected_exposure = 1.0

    if projected_exposure > max_exposure:
        return RiskDecision(
            approved=False,
            rejection_reason=(
                f"Exposure {projected_exposure:.1%} would exceed "
                f"max {max_exposure:.0%}"
            ),
            approved_shares=None,
            stop_price=None,
            notes=f"Current invested: ${portfolio.invested:,.0f}, "
                  f"new position: ${new_position_value:,.0f}",
        )

    atr_stop: float | None = None
    if trade_date is not None:
        atr_stop = calculate_stop_price(entry_price, ticker, trade_date, decision_str)

    stop_loss_pct = risk["stop_loss_pct"]
    if atr_stop is not None:
        stop_price = atr_stop
        stop_method = "ATR"
    elif decision_str == "BUY":
        stop_price = round(entry_price * (1 - stop_loss_pct), 2)
        stop_method = "fixed"
    else:
        stop_price = round(entry_price * (1 + stop_loss_pct), 2)
        stop_method = "fixed"

    notes_parts = [f"Conviction {conviction}/10"]
    if earnings_near:
        notes_parts.append("earnings proximity — position reduced")
    notes_parts.append(f"position {shares} shares @ ${entry_price:.2f}")
    notes_parts.append(f"stop={stop_price:.2f} ({stop_method})")

    return RiskDecision(
        approved=True,
        rejection_reason=None,
        approved_shares=shares,
        stop_price=stop_price,
        notes=", ".join(notes_parts),
    )


# ---------------------------------------------------------------------------
# Stop-loss monitoring
# ---------------------------------------------------------------------------


def check_stop_losses(
    positions: list[dict],
    current_prices: dict[str, float],
) -> list[str]:
    """Return tickers where the current price has breached the stop-loss level.

    For long positions (stop_price < entry_price): triggers when price <= stop.
    For short positions (stop_price > entry_price): triggers when price >= stop.
    """
    triggered: list[str] = []
    for pos in positions:
        ticker = pos["ticker"]
        stop_price = pos.get("stop_price")
        entry_price = pos.get("entry_price")
        current_price = current_prices.get(ticker)

        if stop_price is None or current_price is None or entry_price is None:
            continue

        if stop_price < entry_price and current_price <= stop_price:
            log.warning(
                "STOP-LOSS HIT: %s at $%.2f (stop $%.2f, entry $%.2f)",
                ticker, current_price, stop_price, entry_price,
            )
            triggered.append(ticker)
        elif stop_price > entry_price and current_price >= stop_price:
            log.warning(
                "STOP-LOSS HIT (short): %s at $%.2f (stop $%.2f, entry $%.2f)",
                ticker, current_price, stop_price, entry_price,
            )
            triggered.append(ticker)

    return triggered


# ---------------------------------------------------------------------------
# Kill switch
# ---------------------------------------------------------------------------


def check_kill_switch(
    portfolio_value: float,
    peak_portfolio_value: float,
) -> bool:
    """Return True if portfolio drawdown has breached the kill switch threshold.

    The caller is responsible for persisting the kill switch state.
    """
    cfg = load_config()
    threshold = cfg["risk"]["kill_switch_drawdown"]

    if peak_portfolio_value <= 0:
        return False

    drawdown = (portfolio_value - peak_portfolio_value) / peak_portfolio_value

    if drawdown <= -threshold:
        log.critical(
            "KILL SWITCH ACTIVATED: drawdown %.1f%% exceeds -%.0f%% threshold",
            drawdown * 100, threshold * 100,
        )
        return True
    return False


def reset_kill_switch(*, confirmed: bool = False) -> bool:
    """Reset the kill switch. Requires explicit confirmation.

    Returns True if the reset was performed, False if not confirmed.
    """
    if not confirmed:
        log.warning("Kill switch reset denied — confirmed=True is required")
        return False

    log.info("Kill switch has been manually reset")
    return True


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    log.info("RiskManager loaded successfully")

    cfg = load_config()

    assert position_pct(9) == cfg["conviction_sizing"]["high_pct"]
    assert position_pct(7) == cfg["conviction_sizing"]["medium_pct"]
    assert position_pct(3) == cfg["conviction_sizing"]["low_pct"]

    shares = calculate_shares(8, 100_000, 170.0)
    assert shares > 0, f"Expected positive shares, got {shares}"
    log.info("calculate_shares(conviction=8, portfolio=$100k, price=$170) = %d shares", shares)

    shares_earnings = calculate_shares(8, 100_000, 170.0, earnings_near=True)
    assert shares_earnings < shares, "Earnings proximity should reduce position"
    log.info("calculate_shares with earnings_near=True = %d shares (reduced)", shares_earnings)

    portfolio = PortfolioState(
        total_value=100_000, cash=80_000, invested=20_000,
        peak_value=105_000, open_positions=2, kill_switch_active=False,
    )

    rd = evaluate_trade("BUY", "NVDA", portfolio, [], 450.0, 8)
    assert rd.approved, f"Trade should be approved, got: {rd.rejection_reason}"
    assert rd.approved_shares > 0
    assert rd.stop_price is not None
    assert rd.stop_price < 450.0
    log.info("evaluate_trade BUY NVDA: approved=%s, shares=%d, stop=$%.2f",
             rd.approved, rd.approved_shares, rd.stop_price)

    rd_hold = evaluate_trade("HOLD", "AAPL", portfolio, [], 173.0, 7)
    assert not rd_hold.approved
    assert "HOLD" in rd_hold.rejection_reason

    rd_low = evaluate_trade("BUY", "AAPL", portfolio, [], 173.0, 3)
    assert not rd_low.approved
    assert "Conviction" in rd_low.rejection_reason

    portfolio_ks = PortfolioState(
        total_value=100_000, cash=80_000, invested=20_000,
        peak_value=100_000, open_positions=0, kill_switch_active=True,
    )
    rd_ks = evaluate_trade("BUY", "AAPL", portfolio_ks, [], 173.0, 8)
    assert not rd_ks.approved
    assert "Kill switch" in rd_ks.rejection_reason

    rd_dup = evaluate_trade("BUY", "AAPL", portfolio,
                            [{"ticker": "AAPL"}], 173.0, 8)
    assert not rd_dup.approved
    assert "Already holding" in rd_dup.rejection_reason

    stops = check_stop_losses(
        [{"ticker": "AAPL", "entry_price": 173.0, "stop_price": 166.08}],
        {"AAPL": 165.0},
    )
    assert "AAPL" in stops

    stops_safe = check_stop_losses(
        [{"ticker": "AAPL", "entry_price": 173.0, "stop_price": 166.08}],
        {"AAPL": 172.0},
    )
    assert "AAPL" not in stops_safe

    assert check_kill_switch(85_000, 100_000) is True
    assert check_kill_switch(95_000, 100_000) is False

    assert reset_kill_switch(confirmed=False) is False
    assert reset_kill_switch(confirmed=True) is True

    log.info("risk_manager.py self-test passed")
