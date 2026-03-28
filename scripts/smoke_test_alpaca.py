#!/usr/bin/env python3
"""
Local Alpaca paper smoke test: auth, clock, optional round-trip market order.

Loads .env from repo root, uses the same broker stack as production (get_broker).

Usage:
  python scripts/smoke_test_alpaca.py
  python scripts/smoke_test_alpaca.py --ticker AAPL --qty 1
  python scripts/smoke_test_alpaca.py --dry-run   # only auth + clock + positions, no orders

Market orders when the US equity session is closed may be rejected or stay pending;
re-run during regular hours (09:30–16:00 ET) for a full open/close test.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _long_shares_for(broker, ticker: str) -> int:
    for p in broker.get_open_positions():
        if p["ticker"] == ticker and p["side"] == "long":
            return int(p["shares"])
    return 0


def _wait_until_long(
    broker,
    ticker: str,
    min_shares: int,
    *,
    timeout_sec: float,
    poll_sec: float,
) -> bool:
    """Poll until we hold at least min_shares long, or timeout."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _long_shares_for(broker, ticker) >= min_shares:
            return True
        time.sleep(poll_sec)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Alpaca paper connection smoke test")
    parser.add_argument("--ticker", default="AAPL", help="Symbol for test orders")
    parser.add_argument("--qty", type=int, default=1, help="Shares per leg (buy then sell)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Skip orders; only check credentials, clock, account, positions",
    )
    args = parser.parse_args()

    from dotenv import load_dotenv

    load_dotenv(_ROOT / ".env")

    from config.loader import load_config
    from execution.broker_factory import get_broker

    cfg = load_config()
    paper = bool(cfg.get("execution", {}).get("paper", True))
    broker_name = cfg.get("execution", {}).get("broker", "")

    print(f"Config: broker={broker_name!r} paper={paper}")
    if broker_name.lower() != "alpaca":
        print("ERROR: config execution.broker must be 'alpaca' for this script.")
        return 2

    try:
        broker = get_broker()
    except EnvironmentError as exc:
        print(f"ERROR: {exc}")
        return 2

    val = broker.get_account_value()
    print(f"Portfolio value (paper): {val!r}")

    open_now = broker.is_market_open()
    print(f"US equity market open (Alpaca clock): {open_now}")

    px = broker.get_current_price(args.ticker)
    print(f"Latest bar close for {args.ticker}: {px!r}")

    positions_before = broker.get_open_positions()
    print(f"Open positions before: {len(positions_before)}")
    for p in positions_before:
        print(f"  {p}")

    if args.dry_run:
        print("Dry run: no orders sent.")
        return 0 if val is not None else 1

    if not open_now:
        print(
            "\nWARNING: Market is closed. DAY market orders may stay pending until the next open.\n"
            "Re-run during 09:30-16:00 ET (weekdays) for a quick round-trip.\n"
            "Attempting buy anyway to surface any auth/API errors...\n"
        )

    print(f"\n--- BUY {args.qty} {args.ticker} (market) ---")
    buy = broker.place_market_order(args.ticker, args.qty, "buy")
    print(f"  success={buy.success} order_id={buy.order_id!r} filled_price={buy.filled_price!r} error={buy.error!r}")
    if not buy.success:
        return 1

    # Alpaca rejects opposite-side market orders while the buy is still open (wash-trade rule).
    wait_cap = 20.0 if not open_now else 120.0
    print(f"  Waiting for long position to appear (up to {wait_cap:.0f}s, poll 2s)...")
    filled = _wait_until_long(broker, args.ticker, args.qty, timeout_sec=wait_cap, poll_sec=2.0)
    if not filled:
        print(
            "\nBuy was accepted but no filled long position yet. Not sending sell (avoids wash-trade error).\n"
            "Check open orders in Alpaca Paper dashboard; cancel a stuck DAY order if you re-run this script.\n"
        )
        return 1

    positions_mid = broker.get_open_positions()
    print(f"Open positions after buy fills: {len(positions_mid)}")
    for p in positions_mid:
        if p["ticker"] == args.ticker:
            print(f"  {p}")

    time.sleep(2)

    print(f"\n--- SELL {args.qty} {args.ticker} (market) ---")
    sell = broker.place_market_order(args.ticker, args.qty, "sell")
    print(f"  success={sell.success} order_id={sell.order_id!r} filled_price={sell.filled_price!r} error={sell.error!r}")
    if not sell.success:
        print("ERROR: Sell failed - you may still hold the position; check Alpaca dashboard.")
        return 1

    time.sleep(1)
    positions_after = broker.get_open_positions()
    print(f"\nOpen positions after sell: {len(positions_after)}")
    leftover = [p for p in positions_after if p["ticker"] == args.ticker]
    if leftover:
        print(f"WARNING: Still have {args.ticker} position: {leftover}")
    else:
        print(f"No open {args.ticker} position (round-trip complete).")

    print("\nSmoke test finished OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
