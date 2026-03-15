"""
broker_factory.py — Instantiates the correct broker from config.yaml.

Uses lazy imports so that alpaca-py is only loaded when broker=alpaca,
and ib_insync is only loaded when broker=ibkr.
"""

from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config
from execution.base_broker import BaseBroker


def get_broker() -> BaseBroker:
    """Return a broker instance based on ``execution.broker`` in config.yaml.

    Raises:
        ValueError: If the configured broker name is not recognised.
    """
    cfg = load_config()
    provider = cfg.get("execution", {}).get("broker", "").lower()

    if provider == "alpaca":
        from execution.alpaca_broker import AlpacaBroker
        return AlpacaBroker(cfg)

    if provider == "ibkr":
        from execution.ibkr_broker import IBKRBroker
        return IBKRBroker()

    raise ValueError(
        f"Unknown broker: {provider}. Valid options: alpaca, ibkr"
    )
