"""
Trend Catcher — Backtrader Data Feeds
Implements: Load 1H + 5-min data as Backtrader feeds from Parquet cache

The data pipeline stores 1-min bars in Parquet. This module resamples
and wraps them as Backtrader data feeds for multi-timeframe backtesting.
"""

from pathlib import Path

import backtrader as bt
import pandas as pd

from data.fetch import load_data, resample


class PandasDataFeed(bt.feeds.PandasData):
    """Backtrader data feed from a pandas DataFrame."""
    params = (
        ("datetime", None),  # Use DataFrame index
        ("open", "open"),
        ("high", "high"),
        ("low", "low"),
        ("close", "close"),
        ("volume", "volume"),
        ("openinterest", -1),  # Not available
    )


def create_feeds(
    cache_dir: str | Path = "data/cache",
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[PandasDataFeed, PandasDataFeed]:
    """
    Create Backtrader data feeds for the Trend Catcher strategy.

    Returns:
        (data_1h, data_5min): Tuple of Backtrader data feeds.
        data_1h is the primary (datas[0]), data_5min is secondary (datas[1]).
    """
    data = load_data(cache_dir=cache_dir, start_date=start_date, end_date=end_date)

    data_1h = PandasDataFeed(
        dataname=data["1h"],
        name="MNQ_1H",
        timeframe=bt.TimeFrame.Minutes,
        compression=60,
    )

    data_5min = PandasDataFeed(
        dataname=data["5min"],
        name="MNQ_5min",
        timeframe=bt.TimeFrame.Minutes,
        compression=5,
    )

    return data_1h, data_5min


def create_crypto_feeds(
    symbol: str = "ETHUSDT",
    cache_dir: str | Path = "data/cache",
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[PandasDataFeed, PandasDataFeed]:
    """
    Create Backtrader data feeds from Binance-cached Parquet data.

    Loads 1-min bars, resamples to 1H and 5-min for multi-timeframe strategy.

    Returns:
        (data_1h, data_5min): Tuple of Backtrader data feeds.
    """
    cache_path = Path(cache_dir)

    # Find cached parquet file for this symbol
    parquet_files = sorted(cache_path.glob(f"{symbol}_1min_*.parquet"))
    if not parquet_files:
        raise FileNotFoundError(
            f"No cached data found for {symbol} in {cache_path}. "
            f"Run fetch_binance_spot_1min('{symbol}') first."
        )

    # Pick the file with the widest date range (parsed from filename)
    best_file = parquet_files[-1]
    best_span = 0
    for f in parquet_files:
        parts = f.stem.replace(f"{symbol}_1min_", "").split("_")
        if len(parts) == 2:
            try:
                d0 = pd.Timestamp(parts[0])
                d1 = pd.Timestamp(parts[1])
                span = (d1 - d0).days
                if span > best_span:
                    best_span = span
                    best_file = f
            except ValueError:
                continue

    df_1min = pd.read_parquet(best_file)

    if start_date:
        df_1min = df_1min.loc[start_date:]
    if end_date:
        df_1min = df_1min.loc[:end_date]

    df_1h = resample(df_1min, "1h")
    df_5min = resample(df_1min, "5min")

    data_1h = PandasDataFeed(
        dataname=df_1h,
        name=f"{symbol}_1H",
        timeframe=bt.TimeFrame.Minutes,
        compression=60,
    )

    data_5min = PandasDataFeed(
        dataname=df_5min,
        name=f"{symbol}_5min",
        timeframe=bt.TimeFrame.Minutes,
        compression=5,
    )

    return data_1h, data_5min


def create_feeds_from_csv(
    csv_1h: str | Path,
    csv_5min: str | Path,
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[PandasDataFeed, PandasDataFeed]:
    """
    Create data feeds from CSV files (for TradingView export validation).

    CSV format expected: datetime, open, high, low, close, volume
    """
    df_1h = pd.read_csv(csv_1h, parse_dates=["datetime"], index_col="datetime")
    df_5min = pd.read_csv(csv_5min, parse_dates=["datetime"], index_col="datetime")

    if start_date:
        df_1h = df_1h.loc[start_date:]
        df_5min = df_5min.loc[start_date:]
    if end_date:
        df_1h = df_1h.loc[:end_date]
        df_5min = df_5min.loc[:end_date]

    data_1h = PandasDataFeed(
        dataname=df_1h,
        name="MNQ_1H",
        timeframe=bt.TimeFrame.Minutes,
        compression=60,
    )

    data_5min = PandasDataFeed(
        dataname=df_5min,
        name="MNQ_5min",
        timeframe=bt.TimeFrame.Minutes,
        compression=5,
    )

    return data_1h, data_5min
