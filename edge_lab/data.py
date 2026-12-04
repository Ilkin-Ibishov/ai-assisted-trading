"""
edge_lab/data.py — Download and cache Binance USDT-M perpetual futures klines.

Source: https://data.binance.vision (public monthly zip archives, no API key).
Cache: edge_lab/cache/{SYMBOL}_{interval}.parquet (UTC index, OHLCV floats).

Usage:
    python -m edge_lab.data --symbols BTCUSDT,ETHUSDT,SOLUSDT --interval 5m --start 2020-01 --end 2026-11
"""

from __future__ import annotations

import argparse
import io
import logging
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

BASE = "https://data.binance.vision/data/futures/um/monthly/klines"
CACHE_DIR = Path(__file__).resolve().parent / "cache"
_COLS = ["open_time", "open", "high", "low", "close", "volume",
         "close_time", "quote_volume", "count", "taker_buy_volume",
         "taker_buy_quote_volume", "ignore"]


def _months(start: str, end: str) -> list[str]:
    return [p.strftime("%Y-%m") for p in pd.period_range(start, end, freq="M")]


def _fetch_month(symbol: str, interval: str, month: str, retries: int = 3) -> pd.DataFrame | None:
    url = f"{BASE}/{symbol}/{interval}/{symbol}-{interval}-{month}.zip"
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                raw = resp.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None  # symbol not listed yet that month
            log.warning("%s attempt %d: %s", url, attempt + 1, exc)
        except Exception as exc:  # network hiccup
            log.warning("%s attempt %d: %s", url, attempt + 1, exc)
        time.sleep(2 * (attempt + 1))
    else:
        raise RuntimeError(f"failed to download {url}")

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        with zf.open(zf.namelist()[0]) as f:
            df = pd.read_csv(f, header=None, names=_COLS)
    # Newer archives include a header row.
    if not str(df.iloc[0]["open_time"]).isdigit():
        df = df.iloc[1:]
    df = df[["open_time", "open", "high", "low", "close", "volume"]].astype(float)
    df.index = pd.to_datetime(df.pop("open_time").astype("int64"), unit="ms", utc=True)
    return df


def download(symbol: str, interval: str, start: str, end: str) -> Path:
    """Download all months, merge with any existing cache, write parquet."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{symbol}_{interval}.parquet"
    have = pd.read_parquet(path) if path.exists() else None
    have_months = set(have.index.strftime("%Y-%m")) if have is not None else set()

    frames = [have] if have is not None else []
    for month in _months(start, end):
        if month in have_months:
            continue
        df = _fetch_month(symbol, interval, month)
        if df is not None:
            frames.append(df)
            log.info("%s %s %s: %d bars", symbol, interval, month, len(df))
    if not frames:
        raise RuntimeError(f"no data for {symbol}")
    out = pd.concat(frames).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    out.to_parquet(path)
    return path


def load(symbol: str, interval: str = "5m", resample: str | None = None) -> pd.DataFrame:
    """Load cached bars; optionally resample (e.g. '1h', '4h', '1D')."""
    df = pd.read_parquet(CACHE_DIR / f"{symbol}_{interval}.parquet")
    if resample:
        df = df.resample(resample, label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        ).dropna()
    return df


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--interval", default="5m")
    ap.add_argument("--start", default="2020-01")
    ap.add_argument("--end", default="2026-11")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    for sym in args.symbols.split(","):
        p = download(sym, args.interval, args.start, args.end)
        d = pd.read_parquet(p)
        print(f"{sym}: {len(d):,} bars {d.index[0]} -> {d.index[-1]}")
