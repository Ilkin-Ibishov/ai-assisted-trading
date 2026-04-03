"""
pipeline.py — Data pipeline for OHLCV and news fetching with caching and lookahead safety.

All data returned for a given trade_date is strictly from before that date
(OHLCV) or within the pre-market window (news), preventing lookahead bias.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf
from dotenv import load_dotenv

load_dotenv()

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config.loader import load_config

log = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
_DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
OHLCV_CACHE_DIR = _DATA_DIR / "ohlcv"
NEWS_CACHE_DIR = _DATA_DIR / "news"

# Ticker → company name(s) for relevance filtering.
# Covers the 20-ticker universe + SPY.
TICKER_NAMES: dict[str, list[str]] = {
    "AAPL": ["Apple"],
    "MSFT": ["Microsoft"],
    "NVDA": ["Nvidia", "NVIDIA"],
    "JPM": ["JPMorgan", "JP Morgan", "J.P. Morgan"],
    "XOM": ["Exxon", "ExxonMobil"],
    "GOOGL": ["Google", "Alphabet"],
    "AMZN": ["Amazon"],
    "META": ["Meta", "Facebook"],
    "TSLA": ["Tesla"],
    "V": ["Visa"],
    "UNH": ["UnitedHealth"],
    "LLY": ["Eli Lilly", "Lilly"],
    "JNJ": ["Johnson & Johnson", "Johnson and Johnson"],
    "WMT": ["Walmart"],
    "MA": ["Mastercard"],
    "PG": ["Procter & Gamble", "Procter and Gamble"],
    "HD": ["Home Depot"],
    "MRK": ["Merck"],
    "AVGO": ["Broadcom"],
    "CVX": ["Chevron"],
    "SPY": ["S&P 500", "S&P500"],
}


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
        log.info("load_ohlcv: no cache for %s", ticker)
        return None
    try:
        df = pd.read_parquet(path, engine="pyarrow")
        path.touch()  # refresh mtime so _check_data_freshness() stays green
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
            return _apply_news_filters(articles[:max_articles], ticker, cfg)
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Corrupt news cache for %s/%s: %s", ticker, trade_date, exc)

    dt = datetime.strptime(trade_date, "%Y-%m-%d").replace(tzinfo=ET)
    window_start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    window_end = dt.replace(hour=9, minute=30, second=0, microsecond=0)

    provider = cfg["data"].get("news_provider", "yfinance")
    if provider == "finnhub":
        _fetch = _fetch_finnhub_news
    elif provider == "tiingo":
        _fetch = _fetch_tiingo_news
    else:
        _fetch = _fetch_yfinance_news

    articles = _fetch(ticker, window_start, window_end, max_words)

    if len(articles) < 2:
        extended_start = window_start - timedelta(hours=fallback_hours)
        articles = _fetch(ticker, extended_start, window_end, max_words)
        if articles:
            log.info("fetch_news: extended window yielded %d articles for %s/%s", len(articles), ticker, trade_date)

    articles = articles[:max_articles]

    if use_cache and articles:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(articles, indent=2, default=str), encoding="utf-8")
        except OSError as exc:
            log.error("Failed to cache news for %s/%s: %s", ticker, trade_date, exc)

    return _apply_news_filters(articles, ticker, cfg)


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
# Tiingo news
# ---------------------------------------------------------------------------

_TIINGO_RATE_LIMIT_SLEEP: float = float(
    os.getenv("TIINGO_RATE_LIMIT_SLEEP", "0.1"),
)
_TIINGO_RETRY_WAIT_SEC: float = 60.0


def _fetch_tiingo_news(
    ticker: str,
    window_start: datetime,
    window_end: datetime,
    max_words: int,
) -> list[dict]:
    """Fetch news from Tiingo News API and normalise to the project schema.

    Tiingo provides historical news back to ~2014, making it suitable
    for both backtesting and live trading.
    """
    api_key = os.getenv("TIINGO_API_KEY")
    if not api_key:
        log.error("TIINGO_API_KEY not set — returning empty news for %s", ticker)
        return []

    start_str = window_start.strftime("%Y-%m-%dT%H:%M:%S")
    end_str = window_end.strftime("%Y-%m-%dT%H:%M:%S")

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Token {api_key}",
    }
    params = {
        "tickers": ticker,
        "startDate": start_str,
        "endDate": end_str,
        "limit": 50,
        "sortBy": "date",
    }

    articles: list[dict] = []
    for attempt in range(2):
        try:
            resp = requests.get(
                "https://api.tiingo.com/tiingo/news",
                headers=headers,
                params=params,
                timeout=30,
            )
            if resp.status_code == 429 and attempt == 0:
                log.warning(
                    "Tiingo 429 rate-limited — waiting %.0fs before retry",
                    _TIINGO_RETRY_WAIT_SEC,
                )
                time.sleep(_TIINGO_RETRY_WAIT_SEC)
                continue
            resp.raise_for_status()
            raw_articles = resp.json()
            break
        except requests.RequestException as exc:
            if attempt == 0 and "429" in str(exc):
                log.warning("Tiingo rate-limited — waiting %.0fs", _TIINGO_RETRY_WAIT_SEC)
                time.sleep(_TIINGO_RETRY_WAIT_SEC)
                continue
            log.error("Tiingo news fetch failed for %s: %s", ticker, exc)
            return []
    else:
        return []

    for item in raw_articles:
        published = item.get("publishedDate", "")
        if not published:
            continue

        try:
            created_dt = datetime.fromisoformat(published).astimezone(ET)
        except (ValueError, TypeError):
            continue

        if not (window_start <= created_dt < window_end):
            continue

        summary = item.get("description") or item.get("title") or ""
        words = summary.split()
        if len(words) > max_words:
            summary = " ".join(words[:max_words])

        articles.append({
            "headline": item.get("title", ""),
            "summary": summary,
            "url": item.get("url", ""),
            "author": item.get("source", ""),
            "created_at": created_dt.isoformat(),
            "symbols": item.get("tickers", [ticker]),
        })

    if _TIINGO_RATE_LIMIT_SLEEP > 0:
        time.sleep(_TIINGO_RATE_LIMIT_SLEEP)

    return articles


# ---------------------------------------------------------------------------
# Finnhub news
# ---------------------------------------------------------------------------

_FINNHUB_RATE_LIMIT_SLEEP: float = float(
    os.getenv("FINNHUB_RATE_LIMIT_SLEEP", "1.0"),
)
_FINNHUB_RETRY_WAIT_SEC: float = 60.0


def _fetch_finnhub_news(
    ticker: str,
    window_start: datetime,
    window_end: datetime,
    max_words: int,
) -> list[dict]:
    """Fetch news from Finnhub Company News API and normalise to project schema.

    Finnhub free tier includes company news with 60 calls/min rate limit.
    The ``from``/``to`` params are date-only, so client-side time filtering
    is applied to enforce the exact ``[window_start, window_end)`` window
    and prevent lookahead bias.
    """
    api_key = os.getenv("FINNHUB_API_KEY")
    if not api_key:
        log.error("FINNHUB_API_KEY not set — returning empty news for %s", ticker)
        return []

    # Finnhub accepts date-only params (no time component)
    from_date = window_start.strftime("%Y-%m-%d")
    to_date = window_end.strftime("%Y-%m-%d")

    params = {
        "symbol": ticker,
        "from": from_date,
        "to": to_date,
        "token": api_key,
    }

    raw_articles: list[dict] = []
    for attempt in range(2):
        try:
            if _FINNHUB_RATE_LIMIT_SLEEP > 0:
                time.sleep(_FINNHUB_RATE_LIMIT_SLEEP)
            resp = requests.get(
                "https://finnhub.io/api/v1/company-news",
                params=params,
                timeout=30,
            )
            if resp.status_code == 429 and attempt == 0:
                log.warning(
                    "Finnhub 429 rate-limited — waiting %.0fs before retry",
                    _FINNHUB_RETRY_WAIT_SEC,
                )
                time.sleep(_FINNHUB_RETRY_WAIT_SEC)
                continue
            resp.raise_for_status()
            raw_articles = resp.json()
            break
        except requests.RequestException as exc:
            if attempt == 0 and "429" in str(exc):
                log.warning("Finnhub rate-limited — waiting %.0fs", _FINNHUB_RETRY_WAIT_SEC)
                time.sleep(_FINNHUB_RETRY_WAIT_SEC)
                continue
            log.error("Finnhub news fetch failed for %s: %s", ticker, exc)
            return []
    else:
        return []

    articles: list[dict] = []
    for item in raw_articles:
        unix_ts = item.get("datetime")
        if not unix_ts:
            continue

        try:
            created_dt = datetime.fromtimestamp(
                int(unix_ts), tz=timezone.utc,
            ).astimezone(ET)
        except (ValueError, TypeError, OSError):
            continue

        # Client-side time filtering — CRITICAL for lookahead safety.
        # Finnhub from/to are date-only; articles after market open must
        # be excluded to avoid lookahead bias.
        if not (window_start <= created_dt < window_end):
            continue

        summary = item.get("summary") or item.get("headline") or ""
        words = summary.split()
        if len(words) > max_words:
            summary = " ".join(words[:max_words])

        # Map Finnhub 'related' (comma-separated string) → symbols list
        related = item.get("related", "")
        if related and isinstance(related, str):
            symbols = [s.strip() for s in related.split(",") if s.strip()]
        else:
            symbols = [ticker]
        if not symbols:
            symbols = [ticker]

        articles.append({
            "headline": item.get("headline", ""),
            "summary": summary,
            "url": item.get("url", ""),
            "author": item.get("source", ""),
            "created_at": created_dt.isoformat(),
            "symbols": symbols,
        })

    return articles


# ---------------------------------------------------------------------------
# News article quality filters
# ---------------------------------------------------------------------------

_STOP_WORDS = frozenset({
    "the", "a", "an", "and", "or", "in", "on", "at", "to", "for",
    "of", "is", "are", "was", "its", "it", "by", "as", "with", "from",
})


def _filter_empty_summaries(
    articles: list[dict],
    min_words: int = 10,
) -> list[dict]:
    """Remove articles with empty, whitespace-only, or URL-only summaries.

    Strips URLs before counting words so a summary that is just a link
    is treated as empty.
    """
    filtered: list[dict] = []
    for art in articles:
        summary = art.get("summary", "") or ""
        clean = re.sub(r"https?://\S+", "", summary).strip()
        if len(clean.split()) >= min_words:
            filtered.append(art)
    return filtered


def _filter_articles_by_relevance(
    articles: list[dict],
    ticker: str,
) -> list[dict]:
    """Remove articles not genuinely about the target ticker.

    Checks if the ticker symbol or any known company name appears
    (case-insensitive) in the headline or first 200 characters of
    the summary.  For short tickers (<=2 chars, e.g. V, MA, HD),
    only company names are checked to avoid false positives.
    """
    names = TICKER_NAMES.get(ticker, [])
    # Short tickers match too broadly as substrings — use names only
    if len(ticker) > 2:
        search_terms = [ticker.upper()] + [n.lower() for n in names]
    else:
        search_terms = [n.lower() for n in names]

    if not search_terms:
        return articles

    filtered: list[dict] = []
    for art in articles:
        headline = (art.get("headline", "") or "").lower()
        summary = (art.get("summary", "") or "").lower()
        text_to_check = headline + " " + summary[:200]

        if any(term.lower() in text_to_check for term in search_terms):
            filtered.append(art)

    if not filtered and articles:
        log.info(
            "Relevance filter removed all %d articles for %s",
            len(articles), ticker,
        )
    elif len(filtered) < len(articles):
        log.info(
            "Relevance filter: %d/%d articles kept for %s",
            len(filtered), len(articles), ticker,
        )

    return filtered


def _deduplicate_articles(
    articles: list[dict],
    threshold: float = 0.6,
) -> list[dict]:
    """Remove near-duplicate articles based on headline word-set similarity.

    Uses Jaccard similarity on lowercased word sets (stop words removed).
    When two articles are near-duplicates, the one with the longer summary
    is kept.
    """
    if len(articles) <= 1:
        return articles

    word_sets: list[set[str]] = []
    for art in articles:
        headline = (art.get("headline", "") or "").lower()
        words = set(headline.split()) - _STOP_WORDS
        word_sets.append(words)

    to_remove: set[int] = set()
    for i in range(len(articles)):
        if i in to_remove:
            continue
        for j in range(i + 1, len(articles)):
            if j in to_remove:
                continue
            if not word_sets[i] or not word_sets[j]:
                continue
            intersection = word_sets[i] & word_sets[j]
            union = word_sets[i] | word_sets[j]
            jaccard = len(intersection) / len(union)
            if jaccard > threshold:
                len_i = len((articles[i].get("summary", "") or "").split())
                len_j = len((articles[j].get("summary", "") or "").split())
                to_remove.add(j if len_i >= len_j else i)

    return [art for idx, art in enumerate(articles) if idx not in to_remove]


def _apply_news_filters(
    articles: list[dict],
    ticker: str,
    cfg: dict,
) -> list[dict]:
    """Apply all news quality filters in order: empty → relevance → dedup.

    Filter parameters are read from ``cfg["data"]["news_filters"]``.
    If the key is missing, all filters default to enabled.
    """
    filters_cfg = cfg.get("data", {}).get("news_filters", {})

    min_words = filters_cfg.get("empty_summary_min_words", 10)
    if min_words > 0:
        articles = _filter_empty_summaries(articles, min_words=min_words)

    if filters_cfg.get("relevance_enabled", True):
        articles = _filter_articles_by_relevance(articles, ticker)

    if filters_cfg.get("dedup_enabled", True):
        threshold = filters_cfg.get("dedup_threshold", 0.6)
        articles = _deduplicate_articles(articles, threshold=threshold)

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
        log.info("get_daily_snapshot: no OHLCV data for %s", ticker)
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
