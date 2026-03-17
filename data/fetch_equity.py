"""
Equity Data Fetcher — yfinance-based

Downloads and caches daily + intraday data for US equities.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)


def fetch_daily(
    ticker: str,
    start_date: str,
    end_date: str,
    cache_dir: str = "data/cache",
) -> pd.DataFrame:
    """
    Fetch daily OHLCV bars for a single ticker.

    Caches to Parquet for fast reload.
    """
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    filename = cache_path / f"{ticker}_daily_{start_date}_{end_date}.parquet"

    if filename.exists():
        logger.info(f"Loading cached daily data: {filename}")
        return pd.read_parquet(filename)

    logger.info(f"Downloading daily data for {ticker} ({start_date} to {end_date})")
    df = yf.download(ticker, start=start_date, end=end_date, auto_adjust=True)

    if df.empty:
        logger.warning(f"No data returned for {ticker}")
        return df

    # Flatten multi-level columns if yfinance returns them
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df.columns = [c.lower() for c in df.columns]
    df.index.name = "datetime"
    df.to_parquet(filename)
    logger.info(f"Cached daily data: {filename}")
    return df


def fetch_intraday(
    ticker: str,
    period: str = "60d",
    interval: str = "5m",
    cache_dir: str = "data/cache",
) -> pd.DataFrame:
    """
    Fetch intraday OHLCV bars.

    Note: yfinance limits intraday data:
      - 1m: last 7 days
      - 5m: last 60 days
      - 15m: last 60 days

    For longer lookbacks, use IBKR via data/fetch.py.
    """
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    filename = cache_path / f"{ticker}_intraday_{interval}_{period}.parquet"

    if filename.exists():
        logger.info(f"Loading cached intraday data: {filename}")
        return pd.read_parquet(filename)

    logger.info(f"Downloading {interval} data for {ticker} (period={period})")
    df = yf.download(ticker, period=period, interval=interval, auto_adjust=True)

    if df.empty:
        logger.warning(f"No intraday data returned for {ticker}")
        return df

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df.columns = [c.lower() for c in df.columns]
    df.index.name = "datetime"
    df.to_parquet(filename)
    logger.info(f"Cached intraday data: {filename}")
    return df


def fetch_multiple_daily(
    tickers: list[str],
    start_date: str,
    end_date: str,
    cache_dir: str = "data/cache",
) -> dict[str, pd.DataFrame]:
    """
    Fetch daily data for multiple tickers. Returns dict of ticker -> DataFrame.
    """
    result = {}
    for ticker in tickers:
        try:
            df = fetch_daily(ticker, start_date, end_date, cache_dir)
            if not df.empty:
                result[ticker] = df
        except Exception as e:
            logger.warning(f"Failed to fetch {ticker}: {e}")
    return result


def _read_wiki_table(url: str, **kwargs) -> pd.DataFrame:
    """Read HTML table from Wikipedia with proper headers."""
    import requests
    from io import StringIO

    headers = {"User-Agent": "Mozilla/5.0 (compatible; GapBreakout/1.0)"}
    resp = requests.get(url, headers=headers, timeout=10)
    resp.raise_for_status()
    tables = pd.read_html(StringIO(resp.text), **kwargs)
    return tables[0] if tables else pd.DataFrame()


def get_sp500_tickers() -> list[str]:
    """Fetch current S&P 500 ticker list from Wikipedia."""
    try:
        table = _read_wiki_table(
            "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
        )
        return sorted(table["Symbol"].str.replace(".", "-", regex=False).tolist())
    except Exception as e:
        logger.warning(f"Failed to fetch S&P 500 list: {e}")
        return []


def get_nasdaq100_tickers() -> list[str]:
    """Fetch current Nasdaq-100 ticker list from Wikipedia."""
    try:
        table = _read_wiki_table(
            "https://en.wikipedia.org/wiki/Nasdaq-100",
            match="Ticker",
        )
        return sorted(table["Ticker"].tolist())
    except Exception as e:
        logger.warning(f"Failed to fetch Nasdaq-100 list: {e}")
        return []


def resample_intraday(
    df: pd.DataFrame, timeframe: str = "15min"
) -> pd.DataFrame:
    """
    Resample intraday bars to a higher timeframe.

    Args:
        df: Intraday OHLCV DataFrame with DatetimeIndex.
        timeframe: Target timeframe (e.g., '5min', '15min', '1h').
    """
    resampled = df.resample(timeframe).agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }).dropna()
    return resampled
