"""
test_execution.py — Tests for the broker abstraction and executor layer.

All broker interactions are mocked — no real Alpaca API calls.
"""

from __future__ import annotations

import enum
import os
import sys
import types
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


# ---------------------------------------------------------------------------
# Alpaca module stubs — alpaca-py may not be installed in test environments
# ---------------------------------------------------------------------------

def _ensure_alpaca_mocks() -> None:
    """Install minimal alpaca stub, or no-op if real alpaca.trading.enums is already loaded."""
    te_mod = sys.modules.get("alpaca.trading.enums")
    if te_mod is not None:
        cand = getattr(te_mod, "OrderStatus", None)
        try:
            if isinstance(cand, type) and issubclass(cand, enum.Enum):
                return
        except TypeError:
            pass
    alpaca = types.ModuleType("alpaca")
    alpaca_data = types.ModuleType("alpaca.data")
    alpaca_data_hist = types.ModuleType("alpaca.data.historical")
    alpaca_data_requests = types.ModuleType("alpaca.data.requests")
    alpaca_trading = types.ModuleType("alpaca.trading")
    alpaca_trading_client = types.ModuleType("alpaca.trading.client")
    alpaca_trading_enums = types.ModuleType("alpaca.trading.enums")
    alpaca_trading_requests = types.ModuleType("alpaca.trading.requests")

    class OrderSide(enum.Enum):
        BUY = "buy"
        SELL = "sell"

    class TimeInForce(enum.Enum):
        DAY = "day"

    class OrderStatus(enum.Enum):
        ACCEPTED = "accepted"
        FILLED = "filled"
        REJECTED = "rejected"
        CANCELED = "canceled"
        EXPIRED = "expired"
        STOPPED = "stopped"
        SUSPENDED = "suspended"
        DONE_FOR_DAY = "done_for_day"
        NEW = "new"
        PARTIALLY_FILLED = "partially_filled"

    alpaca_data_hist.StockHistoricalDataClient = MagicMock
    alpaca_data_requests.StockLatestBarRequest = MagicMock
    alpaca_trading_client.TradingClient = MagicMock
    alpaca_trading_enums.OrderSide = OrderSide
    alpaca_trading_enums.TimeInForce = TimeInForce
    alpaca_trading_enums.OrderStatus = OrderStatus
    alpaca_trading_requests.MarketOrderRequest = MagicMock

    for name, mod in [
        ("alpaca", alpaca),
        ("alpaca.data", alpaca_data),
        ("alpaca.data.historical", alpaca_data_hist),
        ("alpaca.data.requests", alpaca_data_requests),
        ("alpaca.trading", alpaca_trading),
        ("alpaca.trading.client", alpaca_trading_client),
        ("alpaca.trading.enums", alpaca_trading_enums),
        ("alpaca.trading.requests", alpaca_trading_requests),
    ]:
        sys.modules[name] = mod


_ensure_alpaca_mocks()

from alpaca.trading.enums import OrderStatus  # noqa: E402

from db.db import (
    approve_pending_trade,
    get_pending_trades,
    init_db,
    insert_health_check,
    insert_pending_trade,
)
from execution.base_broker import BaseBroker, OrderResult
from execution.ibkr_broker import IBKRBroker


# ---------------------------------------------------------------------------
# Executor calls send_alert on trade paths; do not hit real Telegram when .env has creds
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _suppress_executor_telegram() -> None:
    with patch("execution.executor.send_alert", return_value=True):
        yield


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_FUTURE = "2099-12-31T23:59:59+00:00"
_PAST = "2020-01-01T00:00:00+00:00"


def _make_mock_broker(
    *,
    market_open: bool = True,
    positions: list[dict] | None = None,
    order_result: OrderResult | None = None,
) -> MagicMock:
    """Build a mock broker with sensible defaults for executor tests."""
    broker = MagicMock(spec=BaseBroker)
    broker.is_market_open.return_value = market_open
    broker.get_open_positions.return_value = positions or []
    broker.place_market_order.return_value = order_result or OrderResult(
        success=True, order_id="test-123",
        filled_price=175.0, shares=10, error=None,
    )
    broker.get_current_price.return_value = 175.0
    return broker


def _insert_approved_pending(db_path: Path, *, expires_at: str = _FUTURE) -> int:
    """Insert a pending trade and approve it.  Returns the row id."""
    trade_id = insert_pending_trade(
        ticker="AAPL", direction="BUY", suggested_shares=10,
        suggested_price=175.0, conviction=8, confidence=0.85,
        primary_reason="Strong momentum", hold_days=5,
        trader_decision_id=None, expires_at=expires_at, db_path=db_path,
    )
    approve_pending_trade(trade_id, db_path=db_path)
    return trade_id


# ---------------------------------------------------------------------------
# Broker abstraction tests
# ---------------------------------------------------------------------------


def test_base_broker_cannot_be_instantiated():
    with pytest.raises(TypeError):
        BaseBroker()


def test_alpaca_broker_missing_keys_raises(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_SECRET_KEY", raising=False)
    # Force re-import so the mock alpaca stubs are used
    if "execution.alpaca_broker" in sys.modules:
        del sys.modules["execution.alpaca_broker"]
    from execution.alpaca_broker import AlpacaBroker
    with pytest.raises(EnvironmentError):
        AlpacaBroker()


def test_broker_factory_returns_alpaca(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "test-secret")
    # Force re-import to pick up clean mocks
    if "execution.alpaca_broker" in sys.modules:
        del sys.modules["execution.alpaca_broker"]
    from execution.alpaca_broker import AlpacaBroker
    with patch.object(AlpacaBroker, "__init__", lambda self, cfg=None: None):
        from execution.broker_factory import get_broker
        broker = get_broker()
        assert isinstance(broker, AlpacaBroker)


def test_broker_factory_unknown_broker_raises(monkeypatch):
    from config.loader import load_config
    cfg = load_config()
    original = cfg.get("execution", {}).get("broker")
    try:
        cfg.setdefault("execution", {})["broker"] = "robinhood"
        from execution.broker_factory import get_broker
        with pytest.raises(ValueError, match="robinhood"):
            get_broker()
    finally:
        if original is not None:
            cfg["execution"]["broker"] = original


def test_ibkr_broker_raises_not_implemented():
    broker = IBKRBroker()
    with pytest.raises(NotImplementedError):
        broker.place_market_order("AAPL", 10, "buy")


def _stub_order(oid, status, *, filled_avg_price=None, filled_qty=None):
    o = MagicMock()
    o.id = oid
    o.status = status
    o.filled_avg_price = filled_avg_price
    o.filled_qty = filled_qty
    return o


def test_alpaca_place_market_order_immediate_fill(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    if "execution.alpaca_broker" in sys.modules:
        del sys.modules["execution.alpaca_broker"]
    from execution.alpaca_broker import AlpacaBroker

    oid = uuid.uuid4()
    trading = MagicMock()
    trading.submit_order.return_value = _stub_order(
        oid, OrderStatus.FILLED, filled_avg_price=180.0, filled_qty="5",
    )

    broker = object.__new__(AlpacaBroker)
    broker._trading = trading
    broker._data = MagicMock()
    broker._fill_poll_timeout_sec = 5.0
    broker._fill_poll_interval_sec = 0.01

    r = AlpacaBroker.place_market_order(broker, "AAPL", 10, "buy")
    assert r.success is True
    assert r.filled_price == 180.0
    assert r.shares == 5
    trading.get_order_by_id.assert_not_called()


def test_alpaca_place_market_order_polls_until_filled(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    if "execution.alpaca_broker" in sys.modules:
        del sys.modules["execution.alpaca_broker"]
    from execution.alpaca_broker import AlpacaBroker

    oid = uuid.uuid4()
    pending = _stub_order(oid, OrderStatus.ACCEPTED, filled_avg_price=None, filled_qty=None)
    filled = _stub_order(oid, OrderStatus.FILLED, filled_avg_price=170.25, filled_qty="10")

    trading = MagicMock()
    trading.submit_order.return_value = pending
    trading.get_order_by_id.return_value = filled

    broker = object.__new__(AlpacaBroker)
    broker._trading = trading
    broker._data = MagicMock()
    broker._fill_poll_timeout_sec = 5.0
    broker._fill_poll_interval_sec = 0.01

    r = AlpacaBroker.place_market_order(broker, "AAPL", 10, "buy")
    assert r.success is True
    assert r.filled_price == 170.25
    assert r.shares == 10
    trading.get_order_by_id.assert_called()


def test_alpaca_place_market_order_poll_timeout(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    if "execution.alpaca_broker" in sys.modules:
        del sys.modules["execution.alpaca_broker"]
    from execution.alpaca_broker import AlpacaBroker

    oid = uuid.uuid4()
    stuck = _stub_order(oid, OrderStatus.ACCEPTED, filled_avg_price=None, filled_qty=None)

    trading = MagicMock()
    trading.submit_order.return_value = stuck
    trading.get_order_by_id.return_value = stuck

    broker = object.__new__(AlpacaBroker)
    broker._trading = trading
    broker._data = MagicMock()
    broker._fill_poll_timeout_sec = 0.15
    broker._fill_poll_interval_sec = 0.05

    r = AlpacaBroker.place_market_order(broker, "AAPL", 10, "buy")
    assert r.success is False
    assert "Timeout waiting for fill" in (r.error or "")


def test_alpaca_place_market_order_terminal_reject(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    if "execution.alpaca_broker" in sys.modules:
        del sys.modules["execution.alpaca_broker"]
    from execution.alpaca_broker import AlpacaBroker

    oid = uuid.uuid4()
    pending = _stub_order(oid, OrderStatus.ACCEPTED, filled_avg_price=None, filled_qty=None)
    rejected = _stub_order(oid, OrderStatus.REJECTED, filled_avg_price=None, filled_qty=None)

    trading = MagicMock()
    trading.submit_order.return_value = pending
    trading.get_order_by_id.return_value = rejected

    broker = object.__new__(AlpacaBroker)
    broker._trading = trading
    broker._data = MagicMock()
    broker._fill_poll_timeout_sec = 5.0
    broker._fill_poll_interval_sec = 0.01

    r = AlpacaBroker.place_market_order(broker, "AAPL", 10, "buy")
    assert r.success is False
    assert "rejected" in (r.error or "").lower()


# ---------------------------------------------------------------------------
# Executor tests
# ---------------------------------------------------------------------------


def test_execute_approved_trade_blocked_by_kill_switch(tmp_db):
    trade_id = _insert_approved_pending(tmp_db)

    insert_health_check(1, 1, 1, 1, 1, "kill switch test", db_path=tmp_db)

    with patch("execution.executor._is_kill_switch_active", return_value=True):
        with patch("execution.executor.get_pending_trade_by_id") as mock_get:
            mock_get.return_value = {
                "id": trade_id, "status": "approved", "ticker": "AAPL",
                "direction": "BUY", "suggested_shares": 10,
                "suggested_price": 175.0, "hold_days": 5,
                "trader_decision_id": None,
                "expires_at": _FUTURE,
            }
            from execution.executor import execute_approved_trade
            result = execute_approved_trade(trade_id)
            assert result.success is False
            assert "kill switch" in result.error.lower()


def test_execute_approved_trade_blocked_if_expired(tmp_db):
    trade_id = _insert_approved_pending(tmp_db, expires_at=_PAST)

    with patch("execution.executor.get_pending_trade_by_id") as mock_get:
        mock_get.return_value = {
            "id": trade_id, "status": "approved", "ticker": "AAPL",
            "direction": "BUY", "suggested_shares": 10,
            "suggested_price": 175.0, "hold_days": 5,
            "trader_decision_id": None,
            "expires_at": _PAST,
        }
        with patch("execution.executor.expire_stale_pending_trades") as mock_expire:
            mock_expire.return_value = 1
            from execution.executor import execute_approved_trade
            result = execute_approved_trade(trade_id)
            assert result.success is False
            assert "expired" in result.error.lower()


def test_execute_approved_trade_blocked_if_market_closed(tmp_db):
    trade_id = _insert_approved_pending(tmp_db)
    mock_broker = _make_mock_broker(market_open=False)

    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_pending_trade_by_id") as mock_get:
            mock_get.return_value = {
                "id": trade_id, "status": "approved", "ticker": "AAPL",
                "direction": "BUY", "suggested_shares": 10,
                "suggested_price": 175.0, "hold_days": 5,
                "trader_decision_id": None,
                "expires_at": _FUTURE,
            }
            with patch("execution.executor.get_broker", return_value=mock_broker):
                from execution.executor import execute_approved_trade
                result = execute_approved_trade(trade_id)
                assert result.success is False
                assert "Market is closed" in result.error


def test_execute_approved_trade_blocked_if_duplicate_position(tmp_db):
    trade_id = _insert_approved_pending(tmp_db)
    mock_broker = _make_mock_broker(
        positions=[{"ticker": "AAPL", "side": "long", "shares": 5,
                     "entry_price": 170.0, "current_price": 175.0}],
    )

    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_pending_trade_by_id") as mock_get:
            mock_get.return_value = {
                "id": trade_id, "status": "approved", "ticker": "AAPL",
                "direction": "BUY", "suggested_shares": 10,
                "suggested_price": 175.0, "hold_days": 5,
                "trader_decision_id": None,
                "expires_at": _FUTURE,
            }
            with patch("execution.executor.get_broker", return_value=mock_broker):
                from execution.executor import execute_approved_trade
                result = execute_approved_trade(trade_id)
                assert result.success is False
                assert "already open" in result.error.lower()


def test_execute_approved_trade_success_calls_place_order(tmp_db):
    trade_id = _insert_approved_pending(tmp_db)
    success_result = OrderResult(
        success=True, order_id="test-123",
        filled_price=175.0, shares=10, error=None,
    )
    mock_broker = _make_mock_broker(order_result=success_result)

    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_pending_trade_by_id") as mock_get:
            mock_get.return_value = {
                "id": trade_id, "status": "approved", "ticker": "AAPL",
                "direction": "BUY", "suggested_shares": 10,
                "suggested_price": 175.0, "hold_days": 5,
                "trader_decision_id": 1,
                "expires_at": _FUTURE,
            }
            with patch("execution.executor.get_broker", return_value=mock_broker):
                with patch("execution.executor.open_trade") as mock_open:
                    from execution.executor import execute_approved_trade
                    result = execute_approved_trade(trade_id)
                    assert result.success is True
                    mock_broker.place_market_order.assert_called_once_with(
                        "AAPL", 10, "buy",
                    )
                    mock_open.assert_called_once()


def test_execute_approved_trade_no_open_trade_without_fill_price(tmp_db):
    """Broker accepts order but provides no fill — do not persist open_trade."""
    trade_id = _insert_approved_pending(tmp_db)
    pending = OrderResult(
        success=True, order_id="pending-1",
        filled_price=None, shares=10, error=None,
    )
    mock_broker = _make_mock_broker(order_result=pending)

    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_pending_trade_by_id") as mock_get:
            mock_get.return_value = {
                "id": trade_id, "status": "approved", "ticker": "AAPL",
                "direction": "BUY", "suggested_shares": 10,
                "suggested_price": 175.0, "hold_days": 5,
                "trader_decision_id": 1,
                "expires_at": _FUTURE,
            }
            with patch("execution.executor.get_broker", return_value=mock_broker):
                with patch("execution.executor.open_trade") as mock_open:
                    from execution.executor import execute_approved_trade
                    result = execute_approved_trade(trade_id)
                    assert result.success is False
                    assert result.order_id == "pending-1"
                    assert "fill price" in (result.error or "").lower()
                    mock_open.assert_not_called()


def test_execute_auto_trade_no_open_trade_without_fill_price(tmp_db):
    mock_broker = _make_mock_broker(
        order_result=OrderResult(
            success=True, order_id="pending-2",
            filled_price=None, shares=10, error=None,
        ),
    )
    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_broker", return_value=mock_broker):
            with patch("execution.executor.open_trade") as mock_open:
                from execution.executor import execute_auto_trade
                result = execute_auto_trade(
                    ticker="AAPL", direction="BUY", shares=10, price=175.0,
                    conviction=8, confidence=0.85, primary_reason="test",
                    hold_days=5, trader_decision_id=1, stop_price=168.0,
                )
                assert result.success is False
                assert result.order_id == "pending-2"
                assert "fill price" in (result.error or "").lower()
                mock_open.assert_not_called()


def test_execute_auto_trade_uses_passed_stop_price(tmp_db):
    """ATR stop from risk_manager must reach open_trade — not recalculated as fixed 4%."""
    atr_stop = 163.50  # distinct from 175.0 * 0.96 = 168.0 (fixed 4%)
    mock_broker = _make_mock_broker(
        order_result=OrderResult(
            success=True, order_id="atr-order",
            filled_price=175.0, shares=10, error=None,
        ),
    )
    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_broker", return_value=mock_broker):
            with patch("execution.executor.open_trade") as mock_open:
                from execution.executor import execute_auto_trade
                result = execute_auto_trade(
                    ticker="AAPL", direction="BUY", shares=10, price=175.0,
                    conviction=8, confidence=0.85, primary_reason="test",
                    hold_days=5, trader_decision_id=1, stop_price=atr_stop,
                )
                assert result.success is True
                call_kwargs = mock_open.call_args[1]
                assert call_kwargs["stop_price"] == atr_stop, (
                    f"Expected ATR stop {atr_stop}, got {call_kwargs['stop_price']} "
                    f"(fixed 4% would be 168.0)"
                )


def test_execute_auto_trade_falls_back_to_fixed_pct_when_stop_price_none(tmp_db):
    """When stop_price=None (ATR unavailable), executor falls back to config stop_loss_pct."""
    mock_broker = _make_mock_broker(
        order_result=OrderResult(
            success=True, order_id="fallback-order",
            filled_price=175.0, shares=10, error=None,
        ),
    )
    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_broker", return_value=mock_broker):
            with patch("execution.executor.open_trade") as mock_open:
                with patch("execution.executor.load_config") as mock_cfg:
                    mock_cfg.return_value = {"risk": {"stop_loss_pct": 0.04}}
                    from execution.executor import execute_auto_trade
                    result = execute_auto_trade(
                        ticker="AAPL", direction="BUY", shares=10, price=175.0,
                        conviction=8, confidence=0.85, primary_reason="test",
                        hold_days=5, trader_decision_id=1, stop_price=None,
                    )
                    assert result.success is True
                    call_kwargs = mock_open.call_args[1]
                    expected_fixed = round(175.0 * (1 - 0.04), 2)  # 168.0
                    assert call_kwargs["stop_price"] == expected_fixed


def test_submit_for_approval_sets_correct_expiry(tmp_db):
    from datetime import datetime, timedelta, timezone

    with patch("execution.executor.insert_pending_trade") as mock_insert:
        mock_insert.return_value = 42
        from execution.executor import submit_for_approval
        result_id = submit_for_approval(
            ticker="AAPL", direction="BUY", suggested_shares=10,
            suggested_price=175.0, conviction=8, confidence=0.85,
            primary_reason="Strong momentum", hold_days=5,
            trader_decision_id=1,
        )
        assert result_id == 42
        call_kwargs = mock_insert.call_args
        expires_at_str = call_kwargs[1].get("expires_at") or call_kwargs[0][9]
        expires_at = datetime.fromisoformat(expires_at_str)
        expected = datetime.now(timezone.utc) + timedelta(minutes=30)
        delta = abs((expires_at - expected).total_seconds())
        assert delta < 5, f"Expiry off by {delta:.1f}s (expected within 5s)"


def test_submit_for_approval_passes_stop_price(tmp_db):
    """stop_price kwarg is forwarded to insert_pending_trade."""
    with patch("execution.executor.insert_pending_trade") as mock_insert:
        mock_insert.return_value = 99
        from execution.executor import submit_for_approval
        submit_for_approval(
            ticker="AAPL", direction="BUY", suggested_shares=10,
            suggested_price=175.0, conviction=8, confidence=0.85,
            primary_reason="test", hold_days=5, trader_decision_id=1,
            stop_price=163.50,
        )
        call_kwargs = mock_insert.call_args[1]
        assert call_kwargs.get("stop_price") == 163.50


def test_execute_approved_trade_uses_stored_stop_price(tmp_db):
    """ATR stop stored in pending_trades row must reach open_trade — not recalculated."""
    atr_stop = 163.50  # distinct from 175.0 * 0.96 = 168.0 (fixed 4%)
    success_result = OrderResult(
        success=True, order_id="atr-approved",
        filled_price=175.0, shares=10, error=None,
    )
    mock_broker = _make_mock_broker(order_result=success_result)

    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_pending_trade_by_id") as mock_get:
            mock_get.return_value = {
                "id": 1, "status": "approved", "ticker": "AAPL",
                "direction": "BUY", "suggested_shares": 10,
                "suggested_price": 175.0, "hold_days": 5,
                "trader_decision_id": 1, "expires_at": _FUTURE,
                "stop_price": atr_stop,
            }
            with patch("execution.executor.get_broker", return_value=mock_broker):
                with patch("execution.executor.open_trade") as mock_open:
                    from execution.executor import execute_approved_trade
                    result = execute_approved_trade(1)
                    assert result.success is True
                    call_kwargs = mock_open.call_args[1]
                    assert call_kwargs["stop_price"] == atr_stop, (
                        f"Expected ATR stop {atr_stop}, got {call_kwargs['stop_price']}"
                    )


def test_execute_approved_trade_falls_back_to_fixed_pct_when_stop_price_none(tmp_db):
    """When stop_price is NULL in the pending trade, fall back to fixed pct with warning."""
    success_result = OrderResult(
        success=True, order_id="fallback-approved",
        filled_price=175.0, shares=10, error=None,
    )
    mock_broker = _make_mock_broker(order_result=success_result)

    with patch("execution.executor._is_kill_switch_active", return_value=False):
        with patch("execution.executor.get_pending_trade_by_id") as mock_get:
            mock_get.return_value = {
                "id": 1, "status": "approved", "ticker": "AAPL",
                "direction": "BUY", "suggested_shares": 10,
                "suggested_price": 175.0, "hold_days": 5,
                "trader_decision_id": 1, "expires_at": _FUTURE,
                "stop_price": None,
            }
            with patch("execution.executor.get_broker", return_value=mock_broker):
                with patch("execution.executor.open_trade") as mock_open:
                    with patch("execution.executor.load_config") as mock_cfg:
                        mock_cfg.return_value = {"risk": {"stop_loss_pct": 0.04}}
                        from execution.executor import execute_approved_trade
                        result = execute_approved_trade(1)
                        assert result.success is True
                        call_kwargs = mock_open.call_args[1]
                        expected_fixed = round(175.0 * (1 - 0.04), 2)  # 168.0
                        assert call_kwargs["stop_price"] == expected_fixed
