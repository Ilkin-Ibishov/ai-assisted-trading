"""
base_broker.py — Abstract broker interface for the AI-assisted trading system.

Defines the OrderResult data contract and BaseBroker ABC that all broker
implementations must satisfy.  No broker-specific imports live here.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class OrderResult:
    """Outcome of a broker order attempt.

    Attributes:
        success:      True if the order was accepted by the broker.
        order_id:     Broker-assigned order identifier, or None on failure.
        filled_price: Execution price if already filled, or None.
        shares:       Number of shares in the order, or None on failure.
        error:        Human-readable error message, or None on success.
    """

    success: bool
    order_id: str | None
    filled_price: float | None
    shares: int | None
    error: str | None


class BaseBroker(ABC):
    """Broker-agnostic interface for order execution and account queries.

    Concrete implementations (AlpacaBroker, IBKRBroker) must override every
    abstract method.  All methods are designed to be safe — they return
    sentinel values on failure instead of raising exceptions.
    """

    @abstractmethod
    def place_market_order(self, ticker: str, shares: int, side: str) -> OrderResult:
        """Submit a market order for *shares* of *ticker*.

        Args:
            ticker: Stock symbol (e.g. "AAPL").
            shares: Positive integer number of shares.
            side:   "buy" or "sell" — no other values accepted.

        Returns:
            OrderResult with success=True and order_id on acceptance,
            or success=False and an error message on any failure.

        Failure modes:
            - Invalid side value → OrderResult(success=False, error=...)
            - Network / API error → OrderResult(success=False, error=str(e))
            - Insufficient funds → OrderResult(success=False, error=...)
        """

    @abstractmethod
    def get_current_price(self, ticker: str) -> float | None:
        """Return the latest known price for *ticker*.

        Returns None on any failure — never raises.

        Failure modes:
            - Ticker not found → None
            - Network / API error → None
            - Market data unavailable → None
        """

    @abstractmethod
    def get_account_value(self) -> float | None:
        """Return total portfolio value including cash and open positions.

        Returns None on any failure — never raises.

        Failure modes:
            - Authentication error → None
            - Network / API error → None
        """

    @abstractmethod
    def is_market_open(self) -> bool:
        """Return True if the market is currently open for trading.

        Returns False on any failure — never raises.

        Failure modes:
            - Network / API error → False
            - Authentication error → False
        """

    @abstractmethod
    def get_open_positions(self) -> list[dict]:
        """Return all open positions as a list of dicts.

        Each dict contains:
            ticker:        str   — stock symbol
            shares:        int   — number of shares held
            side:          str   — "long" or "short"
            entry_price:   float — average entry price
            current_price: float — current market price

        Returns an empty list on any failure — never raises.

        Failure modes:
            - Network / API error → []
            - Authentication error → []
        """
