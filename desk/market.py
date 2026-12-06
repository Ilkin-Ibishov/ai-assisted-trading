"""
desk/market.py — Daily bars and indicators for the Claude paper desk.

Data: yfinance daily OHLCV (2 years) for the universe + SPY + ^VIX.
Indicators are computed with pandas only, from data up to the as-of bar.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

DESK_DIR = Path(__file__).resolve().parent
DATA_DIR = DESK_DIR / "data"


def fetch_bars(tickers: list[str], period: str = "2y", retries: int = 3) -> dict[str, pd.DataFrame]:
    """Download daily bars, retrying tickers yfinance drops. Raises if any is still missing,
    because a missing bar for a held position would skip its stop check."""
    import time
    out: dict[str, pd.DataFrame] = {}
    missing = list(tickers)
    for attempt in range(retries):
        out.update(_download(missing, period))
        missing = [t for t in tickers if t not in out]
        if not missing:
            return out
        log.warning("retrying %s (attempt %d)", missing, attempt + 2)
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"no price data for {missing} after {retries} attempts")


def _download(tickers: list[str], period: str) -> dict[str, pd.DataFrame]:
    import yfinance as yf

    raw = yf.download(tickers, period=period, interval="1d", auto_adjust=False,
                      group_by="ticker", progress=False, threads=True)
    out: dict[str, pd.DataFrame] = {}
    for t in tickers:
        try:
            df = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
            if df.dropna(how="all").empty:
                continue
        except KeyError:
            log.warning("no data for %s", t)
            continue
        df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
        df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
        if not df.empty:
            out[t] = df
    return out


def sector_of(ticker: str) -> str | None:
    """GICS sector via yfinance, cached on disk (sectors rarely change)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / "sectors.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    if ticker in cache:
        return cache[ticker]
    try:
        import yfinance as yf
        sector = yf.Ticker(ticker).info.get("sector") or None
    except Exception as exc:
        log.warning("sector lookup failed for %s: %s", ticker, exc)
        return None
    cache[ticker] = sector
    path.write_text(json.dumps(cache, indent=1))
    return sector


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(),
                    (df["low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()   # Wilder, as TA-Lib


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def indicators(df: pd.DataFrame) -> dict:
    """Latest-bar indicator set for one ticker (df ends at the as-of bar)."""
    c = df["close"]
    last = float(c.iloc[-1])

    def ret(n):
        return round(float(c.iloc[-1] / c.iloc[-1 - n] - 1), 4) if len(c) > n else None

    def sma(n):
        return round(float(c.rolling(n).mean().iloc[-1]), 2) if len(c) >= n else None

    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    hist = macd - macd.ewm(span=9, adjust=False).mean()
    a = float(atr(df).iloc[-1])
    hi52 = float(df["high"].tail(252).max())
    return {
        "close": round(last, 2),
        "ret_1d": ret(1), "ret_5d": ret(5), "ret_20d": ret(20), "ret_60d": ret(60),
        "sma20": sma(20), "sma50": sma(50), "sma200": sma(200),
        "rsi14": round(float(rsi(c).iloc[-1]), 1),
        "macd_hist": round(float(hist.iloc[-1]), 3),
        "atr14": round(a, 2), "atr_pct": round(a / last, 4),
        "from_52w_high": round(last / hi52 - 1, 4),
        "vol_ratio20": round(float(df["volume"].iloc[-1] / df["volume"].tail(20).mean()), 2),
    }


def regime(spy: pd.DataFrame, vix: pd.DataFrame | None) -> str:
    """Same rule as pipeline.orchestrator.compute_market_regime."""
    if len(spy) < 200:
        return "NEUTRAL"
    close, sma200 = float(spy["close"].iloc[-1]), float(spy["close"].rolling(200).mean().iloc[-1])
    v = float(vix["close"].iloc[-1]) if vix is not None and len(vix) else None
    if close > sma200 and v is not None and v < 20:
        return "BULL"
    if close < sma200 and v is not None and v > 20:
        return "BEAR"
    return "NEUTRAL"
