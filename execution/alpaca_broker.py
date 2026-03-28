"""
alpaca_broker.py — Alpaca implementation of BaseBroker.

CRITICAL: This is the ONLY file in the project that may import alpaca-py.
No other file may contain ``from alpaca`` or ``import alpaca`` statements.
"""

from __future__ import annotations

import logging
import os
import time

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestBarRequest
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, OrderStatus, TimeInForce
from alpaca.trading.requests import MarketOrderRequest

from execution.base_broker import BaseBroker, OrderResult

log = logging.getLogger(__name__)

_TERMINAL_REJECT = frozenset({
    OrderStatus.CANCELED,
    OrderStatus.EXPIRED,
    OrderStatus.REJECTED,
    OrderStatus.STOPPED,
    OrderStatus.SUSPENDED,
})


class AlpacaBroker(BaseBroker):
    """Broker implementation backed by Alpaca Markets (paper or live).

    Constructor reads credentials from environment variables and the
    ``execution.paper`` flag from the supplied config dict.
    """

    def __init__(self, cfg: dict | None = None) -> None:
        api_key = os.getenv("ALPACA_API_KEY")
        secret_key = os.getenv("ALPACA_SECRET_KEY")

        if not api_key or not secret_key:
            raise EnvironmentError(
                "ALPACA_API_KEY and ALPACA_SECRET_KEY must be set in the environment. "
                "Add them to your .env file and ensure python-dotenv loads them at startup."
            )

        paper = True
        if cfg and cfg.get("execution", {}).get("paper") is not None:
            paper = bool(cfg["execution"]["paper"])

        self._trading = TradingClient(api_key, secret_key, paper=paper)
        self._data = StockHistoricalDataClient(api_key, secret_key)
        exec_cfg = (cfg or {}).get("execution") or {}
        self._fill_poll_timeout_sec = float(exec_cfg.get("order_fill_poll_timeout_sec", 30))
        self._fill_poll_interval_sec = float(exec_cfg.get("order_fill_poll_interval_sec", 0.25))
        log.info("AlpacaBroker initialised (paper=%s)", paper)

    # ------------------------------------------------------------------
    # BaseBroker interface
    # ------------------------------------------------------------------

    @staticmethod
    def _filled_shares(order, requested_shares: int) -> int:
        if order.filled_qty is not None:
            return max(1, int(float(order.filled_qty)))
        return requested_shares

    def _successful_fill_result(self, order, requested_shares: int) -> OrderResult:
        price = order.filled_avg_price
        if price is None:
            log.error("_successful_fill_result called with null filled_avg_price order=%s", order.id)
            return OrderResult(
                success=False, order_id=str(order.id),
                filled_price=None, shares=None,
                error="Missing filled_avg_price",
            )
        return OrderResult(
            success=True,
            order_id=str(order.id),
            filled_price=float(price),
            shares=self._filled_shares(order, requested_shares),
            error=None,
        )

    def _wait_for_fill_after_submit(self, order, requested_shares: int) -> OrderResult:
        """Poll get_order_by_id until FILLED, terminal failure, or timeout."""
        oid = order.id
        deadline = time.monotonic() + self._fill_poll_timeout_sec
        current = order

        while True:
            status = current.status

            if status == OrderStatus.FILLED and current.filled_avg_price is not None:
                return self._successful_fill_result(current, requested_shares)

            # Partially filled DAY / session-end: Alpaca may stop with fill data
            if status == OrderStatus.DONE_FOR_DAY and current.filled_avg_price is not None:
                return self._successful_fill_result(current, requested_shares)

            if status in _TERMINAL_REJECT:
                return OrderResult(
                    success=False,
                    order_id=str(current.id),
                    filled_price=None,
                    shares=None,
                    error=f"Order ended: {status.value}",
                )

            if time.monotonic() >= deadline:
                return OrderResult(
                    success=False,
                    order_id=str(current.id),
                    filled_price=None,
                    shares=None,
                    error=(
                        f"Timeout waiting for fill after {self._fill_poll_timeout_sec:.0f}s "
                        f"(status={status.value})"
                    ),
                )

            time.sleep(self._fill_poll_interval_sec)
            try:
                current = self._trading.get_order_by_id(oid)
            except Exception as exc:
                log.error("get_order_by_id failed for %s: %s", oid, exc)
                return OrderResult(
                    success=False,
                    order_id=str(oid),
                    filled_price=None,
                    shares=None,
                    error=str(exc),
                )

    def place_market_order(self, ticker: str, shares: int, side: str) -> OrderResult:
        if side not in ("buy", "sell"):
            return OrderResult(
                success=False, order_id=None, filled_price=None,
                shares=None, error=f"Invalid side '{side}': must be 'buy' or 'sell'",
            )
        try:
            order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
            req = MarketOrderRequest(
                symbol=ticker,
                qty=shares,
                side=order_side,
                time_in_force=TimeInForce.DAY,
            )
            order = self._trading.submit_order(req)

            if order.filled_avg_price is not None:
                return self._successful_fill_result(order, shares)

            return self._wait_for_fill_after_submit(order, shares)
        except Exception as exc:
            log.error("place_market_order failed for %s: %s", ticker, exc)
            return OrderResult(
                success=False, order_id=None, filled_price=None,
                shares=None, error=str(exc),
            )

    def get_current_price(self, ticker: str) -> float | None:
        try:
            req = StockLatestBarRequest(symbol_or_symbols=ticker)
            bars = self._data.get_stock_latest_bar(req)
            bar = bars.get(ticker)
            if bar is None:
                return None
            return float(bar.close)
        except Exception as exc:
            log.error("get_current_price failed for %s: %s", ticker, exc)
            return None

    def get_account_value(self) -> float | None:
        try:
            account = self._trading.get_account()
            return float(account.portfolio_value)
        except Exception as exc:
            log.error("get_account_value failed: %s", exc)
            return None

    def is_market_open(self) -> bool:
        try:
            clock = self._trading.get_clock()
            return bool(clock.is_open)
        except Exception as exc:
            log.error("is_market_open failed: %s", exc)
            return False

    def get_open_positions(self) -> list[dict]:
        try:
            positions = self._trading.get_all_positions()
            result: list[dict] = []
            for pos in positions:
                result.append({
                    "ticker": pos.symbol,
                    "shares": int(pos.qty),
                    "side": "long" if pos.side.value == "long" else "short",
                    "entry_price": float(pos.avg_entry_price),
                    "current_price": float(pos.current_price),
                })
            return result
        except Exception as exc:
            log.error("get_open_positions failed: %s", exc)
            return []
