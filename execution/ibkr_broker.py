"""
ibkr_broker.py — Interactive Brokers stub implementation of BaseBroker.

This stub exists so the broker abstraction is complete and the factory can
reference IBKR without crashing on import.  Implement this file when
transitioning from paper trading (Alpaca) to live trading via Interactive
Brokers.

To implement:
    1. Install ib_insync (``pip install ib_insync``)
    2. Add IBKR credentials to .env
    3. Implement every method below using the IB API
    4. See PROJECT_SPEC.md Step 17 for full requirements
"""

from __future__ import annotations

from execution.base_broker import BaseBroker, OrderResult

_NOT_IMPL_MSG = (
    "IBKR broker not yet implemented. "
    "To implement: install ib_insync, add IBKR credentials to .env, "
    "and implement IBKRBroker methods in execution/ibkr_broker.py. "
    "See PROJECT_SPEC.md Step 17."
)


class IBKRBroker(BaseBroker):
    """Stub broker for Interactive Brokers — raises on every call."""

    def place_market_order(self, ticker: str, shares: int, side: str) -> OrderResult:
        raise NotImplementedError(_NOT_IMPL_MSG)

    def get_current_price(self, ticker: str) -> float | None:
        raise NotImplementedError(_NOT_IMPL_MSG)

    def get_account_value(self) -> float | None:
        raise NotImplementedError(_NOT_IMPL_MSG)

    def is_market_open(self) -> bool:
        raise NotImplementedError(_NOT_IMPL_MSG)

    def get_open_positions(self) -> list[dict]:
        raise NotImplementedError(_NOT_IMPL_MSG)
