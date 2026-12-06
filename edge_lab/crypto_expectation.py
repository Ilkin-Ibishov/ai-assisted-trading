"""
edge_lab/crypto_expectation.py — What the crypto paper desk should expect.

Runs the desk's exact pre-registered rule (1h Donchian 120/24, long only) on the
desk's 10 coins with Binance SPOT costs (0.1% fee + 0.05% slippage per side, no
funding), 2024-01 .. 2026-11. No parameters are fitted here: this is the
benchmark the live paper results get compared with.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from edge_lab import engine
from edge_lab.data import load
from edge_lab.strategies import donchian_breakout

COINS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
         "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "LINKUSDT", "LTCUSDT"]
SPOT = engine.Costs(fee=0.001, slippage=0.0005, funding_per_8h=0.0)

if __name__ == "__main__":
    frames, rows = [], []
    for c in COINS:
        b = load(c, "1h")
        res = engine.run(b, donchian_breakout(b, entry=120, exit=24, long_only=True), SPOT).loc["2024-01-01":]
        m = engine.metrics(res)
        bh = b["close"].loc["2024-01-01":]
        rows.append({"coin": c, **{k: m[k] for k in ("trades", "win_rate", "profit_factor", "avg_trade_bps",
                                                     "cagr", "sharpe", "max_dd", "exposure")},
                     "buy_hold_cagr": round((bh.iloc[-1] / bh.iloc[0]) ** (365.25 / ((bh.index[-1] - bh.index[0]).days)) - 1, 3)})
        frames.append(res)
    port = sum(f[["gross", "cost", "net"]] for f in frames) / len(frames)
    port["pos"] = sum(np.sign(f["pos"]) for f in frames)
    pm = engine.metrics(port)
    t = pd.concat([engine.trades(f) for f in frames])
    weeks = (port.index[-1] - port.index[0]).days / 7
    print(pd.DataFrame(rows).to_string(index=False))
    print(f"\nPORTFOLIO (equal weight, 10 coins): trades {len(t)} ({len(t) / weeks:.1f}/week), "
          f"win {np.mean(t > 0):.1%}, PF {t[t > 0].sum() / -t[t <= 0].sum():.2f}, avg {t.mean() * 1e4:.0f} bps, "
          f"CAGR {pm['cagr']:.1%}, Sharpe {pm['sharpe']}, MaxDD {pm['max_dd']:.1%}")
    # Monte-Carlo-free sanity: how many trades per 2 / 4 weeks the desk should see.
    print(f"Expected closed trades: ~{len(t) / weeks * 2:.0f} per 2 weeks, ~{len(t) / weeks * 4:.0f} per 4 weeks")
