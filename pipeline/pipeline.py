"""
pipeline.py — Data pipeline for OHLCV and news fetching with caching and lookahead safety.

All data returned for a given trade_date is strictly from before that date
(OHLCV) or within the pre-market window (news), preventing lookahead bias.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config

log = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
OHLCV_CACHE_DIR = Path("data/ohlcv")
NEWS_CACHE_DIR = Path("data/news")


# ---------------------------------------------------------------------------
# OHLCV
# ---------------------------------------------------------------------------


def fetch_ohlcv(
    tickers: list[str],
    start: str,
    end: str,
    *,
    save: bool = True,
) -> dict[str, pd.DataFrame]:
    """Download OHLCV data from yfinance for *tickers* between *start* and *end*.

    Args:
        tickers: List of ticker symbols.
        start: Start date (YYYY-MM-DD, inclusive).
        end: End date (YYYY-MM-DD, inclusive).
        save: If True, persist each ticker to parquet cache.

    Returns:
        Dict mapping ticker -> DataFrame with lowercase columns and DatetimeIndex.
    """
    results: dict[str, pd.DataFrame] = {}

    for ticker in tickers:
        try:
            df = yf.download(
                ticker,
                start=start,
                end=end,
                auto_adjust=True,
                progress=False,
            )

            if df.empty:
                log.warning("fetch_ohlcv: no data returned for %s", ticker)
                continue

            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)

            df.columns = [c.lower() for c in df.columns]
            results[ticker] = df
            log.info("fetch_ohlcv: downloaded %s (%d rows)", ticker, len(df))

            if save:
                _save_ohlcv_cache(ticker, df)

        except Exception as exc:
            log.error("fetch_ohlcv failed for %s: %s", ticker, exc)

        if len(tickers) > 1:
            time.sleep(0.3)

    return results


def _save_ohlcv_cache(ticker: str, df: pd.DataFrame) -> None:
    """Write a ticker DataFrame to parquet cache."""
    try:
        OHLCV_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = OHLCV_CACHE_DIR / f"{ticker}.parquet"
        df.to_parquet(path, engine="pyarrow")
    except (OSError, Exception) as exc:
        log.error("Failed to cache OHLCV for %s: %s", ticker, exc)


def load_ohlcv(ticker: str) -> pd.DataFrame | None:
    """Load OHLCV data from parquet cache.

    Returns None if the cache file does not exist.
    """
    path = OHLCV_CACHE_DIR / f"{ticker}.parquet"
    if not path.exists():
        log.warning("load_ohlcv: no cache for %s", ticker)
        return None
    try:
        df = pd.read_parquet(path, engine="pyarrow")
        log.info("load_ohlcv: loaded %s from cache (%d rows)", ticker, len(df))
        return df
    except Exception as exc:
        log.error("load_ohlcv failed for %s: %s", ticker, exc)
        return None


def _filter_ohlcv_before(df: pd.DataFrame, trade_date) -> pd.DataFrame:
    """Return only rows strictly before *trade_date* (no lookahead)."""
    cutoff = pd.Timestamp(trade_date)
    if df.index.tz is not None and cutoff.tz is None:
        cutoff = cutoff.tz_localize(df.index.tz)
    elif df.index.tz is None and cutoff.tz is not None:
        cutoff = cutoff.tz_localize(None)
    return df[df.index < cutoff]


# ---------------------------------------------------------------------------
# News
# ---------------------------------------------------------------------------


def fetch_news_for_day(
    ticker: str,
    trade_date: str,
    *,
    max_articles: int | None = None,
    use_cache: bool = True,
) -> list[dict]:
    """Fetch news articles for *ticker* relevant to *trade_date*.

    The news window is midnight ET to 09:30 ET on trade_date.
    If fewer than 2 articles are found, the window extends 48 h back.

    Args:
        ticker: Stock symbol.
        trade_date: YYYY-MM-DD string.
        max_articles: Cap on returned articles (default from config).
        use_cache: If True, check/write JSON cache first.

    Returns:
        List of normalised article dicts with keys:
        headline, summary, url, author, created_at, symbols.
    """
    cfg = load_config()
    if max_articles is None:
        max_articles = cfg["data"]["news_articles_per_ticker"]
    fallback_hours = cfg["data"]["news_fallback_hours"]
    max_words = cfg["data"]["max_article_words"]

    cache_path = NEWS_CACHE_DIR / ticker / f"{trade_date}.json"

    if use_cache and cache_path.exists():
        try:
            articles = json.loads(cache_path.read_text(encoding="utf-8"))
            log.info("fetch_news: loaded %d cached articles for %s/%s", len(articles), ticker, trade_date)
            return articles[:max_articles]
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Corrupt news cache for %s/%s: %s", ticker, trade_date, exc)

    dt = datetime.strptime(trade_date, "%Y-%m-%d").replace(tzinfo=ET)
    window_start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    window_end = dt.replace(hour=9, minute=30, second=0, microsecond=0)

    articles = _fetch_yfinance_news(ticker, window_start, window_end, max_words)

    if len(articles) < 2:
        extended_start = window_start - timedelta(hours=fallback_hours)
        articles = _fetch_yfinance_news(ticker, extended_start, window_end, max_words)
        if articles:
            log.info("fetch_news: extended window yielded %d articles for %s/%s", len(articles), ticker, trade_date)

    articles = articles[:max_articles]

    if use_cache and articles:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(articles, indent=2, default=str), encoding="utf-8")
        except OSError as exc:
            log.error("Failed to cache news for %s/%s: %s", ticker, trade_date, exc)

    return articles


def _fetch_yfinance_news(
    ticker: str,
    window_start: datetime,
    window_end: datetime,
    max_words: int,
) -> list[dict]:
    """Pull news from yfinance and normalise to the project schema.

    yfinance only returns recent news, so this will return an empty list
    for historical dates. A future integration (e.g. Alpaca News API)
    can replace this function.
    """
    try:
        t = yf.Ticker(ticker)
        raw_news = t.news if hasattr(t, "news") and t.news else []
    except Exception as exc:
        log.error("yfinance news fetch failed for %s: %s", ticker, exc)
        return []

    articles: list[dict] = []
    for item in raw_news:
        created_ts = item.get("providerPublishTime")
        if created_ts is None:
            continue

        if isinstance(created_ts, (int, float)):
            created_dt = datetime.fromtimestamp(created_ts, tz=timezone.utc).astimezone(ET)
        else:
            continue

        if not (window_start <= created_dt < window_end):
            continue

        summary = item.get("summary", item.get("title", ""))
        words = summary.split()
        if len(words) > max_words:
            summary = " ".join(words[:max_words])

        articles.append({
            "headline": item.get("title", ""),
            "summary": summary,
            "url": item.get("link", ""),
            "author": item.get("publisher", ""),
            "created_at": created_dt.isoformat(),
            "symbols": item.get("relatedTickers", [ticker]),
        })

    return articles


# ---------------------------------------------------------------------------
# Daily snapshots
# ---------------------------------------------------------------------------


def get_daily_snapshot(ticker: str, trade_date) -> dict:
    """Build a lookahead-safe data snapshot for one ticker on one date.

    Returns the schema defined in context/data_pipeline.md.
    """
    if not isinstance(trade_date, str):
        trade_date = pd.Timestamp(trade_date).strftime("%Y-%m-%d")
    cfg = load_config()
    short_window = cfg["data"]["ohlcv_short_window"]
    long_window = cfg["data"]["ohlcv_long_window"]

    df = load_ohlcv(ticker)
    if df is None or df.empty:
        log.warning("get_daily_snapshot: no OHLCV data for %s", ticker)
        return {"ticker": ticker, "trade_date": trade_date, "ohlcv_today": None,
                "ohlcv_5d": [], "ohlcv_20d": [], "news": []}

    df_past = _filter_ohlcv_before(df, trade_date)
    if df_past.empty:
        log.warning("get_daily_snapshot: no historical data before %s for %s", trade_date, ticker)
        return {"ticker": ticker, "trade_date": trade_date, "ohlcv_today": None,
                "ohlcv_5d": [], "ohlcv_20d": [], "news": []}

    def _row_to_dict(row: pd.Series, date_val: object) -> dict:
        return {
            "date": str(date_val)[:10],
            "open": float(row.get("open", 0)),
            "high": float(row.get("high", 0)),
            "low": float(row.get("low", 0)),
            "close": float(row.get("close", 0)),
            "volume": int(row.get("volume", 0)),
        }

    ohlcv_today = _row_to_dict(df_past.iloc[-1], df_past.index[-1])
    ohlcv_short = [
        _row_to_dict(df_past.iloc[i], df_past.index[i])
        for i in range(max(0, len(df_past) - short_window), len(df_past))
    ]
    ohlcv_long = [
        _row_to_dict(df_past.iloc[i], df_past.index[i])
        for i in range(max(0, len(df_past) - long_window), len(df_past))
    ]

    news = fetch_news_for_day(ticker, trade_date)

    return {
        "ticker": ticker,
        "trade_date": trade_date,
        "ohlcv_today": ohlcv_today,
        "ohlcv_5d": ohlcv_short,
        "ohlcv_20d": ohlcv_long,
        "news": news,
    }


def build_universe_snapshots(trade_date: str) -> dict[str, dict]:
    """Build daily snapshots for every ticker in the configured universe."""
    cfg = load_config()
    tickers = cfg["universe"]["tickers"]
    snapshots: dict[str, dict] = {}

    for ticker in tickers:
        try:
            snapshots[ticker] = get_daily_snapshot(ticker, trade_date)
        except Exception as exc:
            log.error("Snapshot failed for %s on %s: %s", ticker, trade_date, exc)

    log.info("build_universe_snapshots: built %d/%d for %s", len(snapshots), len(tickers), trade_date)
    return snapshots


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    log.info("Pipeline module loaded")

    test_ticker = "AAPL"
    test_end = "2024-01-10"
    test_start = "2023-12-01"
    trade_date = "2024-01-08"

    data = fetch_ohlcv([test_ticker], test_start, test_end)
    assert test_ticker in data, f"fetch_ohlcv did not return {test_ticker}"

    df_cached = load_ohlcv(test_ticker)
    assert df_cached is not None, "load_ohlcv returned None after fetch"

    df_safe = _filter_ohlcv_before(df_cached, trade_date)
    td = pd.Timestamp(trade_date)
    if df_safe.index.tz is not None:
        td = td.tz_localize(df_safe.index.tz)
    assert df_safe.index.max() < td, (
        f"Lookahead violation: max date {df_safe.index.max()} >= {trade_date}"
    )
    log.info("Lookahead safety check passed")

    log.info("pipeline.py self-test passed")
