"""
Binance Spot — Historical OHLCV Data Fetcher
Downloads 1-min bars from Binance public REST API, caches to Parquet.

Output format matches IBKR pipeline: DatetimeIndex (UTC), columns [open, high, low, close, volume].
"""

import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

logger = logging.getLogger(__name__)

BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"
MAX_LIMIT = 1000  # Binance max per request
RATE_LIMIT_DELAY = 0.25  # seconds between requests (conservative)

CACHE_DIR = Path(__file__).parent / "cache"


def _ts_ms(dt_str: str) -> int:
    """Convert 'YYYY-MM-DD' string to milliseconds since epoch."""
    dt = datetime.strptime(dt_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def fetch_binance_spot_1min(
    symbol: str = "ETHUSDT",
    start_date: str = "2025-03-01",
    end_date: str = "2026-03-01",
    cache_dir: str | Path = CACHE_DIR,
) -> pd.DataFrame:
    """
    Download 1-minute OHLCV bars from Binance spot market.

    Paginates in 1000-bar chunks. Caches result as Parquet.

    Args:
        symbol: Binance trading pair (e.g., "ETHUSDT", "BTCUSDT").
        start_date: Start date as "YYYY-MM-DD".
        end_date: End date as "YYYY-MM-DD".
        cache_dir: Directory for Parquet cache files.

    Returns:
        DataFrame with columns [open, high, low, close, volume] and DatetimeIndex (UTC).
    """
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    cache_file = cache_path / f"{symbol}_1min_{start_date}_{end_date}.parquet"

    if cache_file.exists():
        logger.info(f"Loading cached data from {cache_file}")
        return pd.read_parquet(cache_file)

    start_ms = _ts_ms(start_date)
    end_ms = _ts_ms(end_date)

    all_rows = []
    current_start = start_ms
    chunk_count = 0

    logger.info(f"Fetching {symbol} 1-min bars from Binance: {start_date} to {end_date}")

    while current_start < end_ms:
        chunk_count += 1
        params = {
            "symbol": symbol,
            "interval": "1m",
            "startTime": current_start,
            "endTime": end_ms,
            "limit": MAX_LIMIT,
        }

        resp = requests.get(BINANCE_KLINES_URL, params=params, timeout=30)
        resp.raise_for_status()
        klines = resp.json()

        if not klines:
            logger.info(f"  No more data after chunk {chunk_count}")
            break

        all_rows.extend(klines)

        # Move start to after the last received bar
        last_open_time = klines[-1][0]
        current_start = last_open_time + 60_000  # +1 minute in ms

        if chunk_count % 50 == 0:
            logger.info(f"  Chunk {chunk_count}: {len(all_rows):,} bars so far")

        time.sleep(RATE_LIMIT_DELAY)

    if not all_rows:
        raise ValueError(f"No data retrieved from Binance for {symbol}")

    # Binance kline format: [open_time, open, high, low, close, volume, close_time, ...]
    df = pd.DataFrame(all_rows, columns=[
        "open_time", "open", "high", "low", "close", "volume",
        "close_time", "quote_volume", "trades", "taker_buy_base",
        "taker_buy_quote", "ignore",
    ])

    # Convert types
    df["timestamp"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = df[col].astype(float)

    df = df.set_index("timestamp")
    df = df[["open", "high", "low", "close", "volume"]]
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="first")]

    # Cache to Parquet
    df.to_parquet(cache_file)
    logger.info(f"Cached {len(df):,} bars to {cache_file}")

    return df
