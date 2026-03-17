"""
Trend Catcher — IBKR Data Pipeline
Implements: Historical data download, Parquet caching, timeframe resampling

Data strategy: Download 1-min bars from IBKR, resample locally to 5-min/1H/daily.
Uses ib_async (maintained fork of ib_insync) for Python 3.12+ compatibility.

Supported symbols: MNQ, MES, M2K (quarterly), MGC (bi-monthly gold), MCL (monthly crude).
"""

import asyncio
import logging
import time
from datetime import timedelta
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

# Default cache directory
CACHE_DIR = Path(__file__).parent / "cache"

# IBKR request limits: max 2 years for futures, chunked into segments
# to avoid pacing violations (max ~60 requests per 10 min)
MAX_DURATION_PER_REQUEST = "1 W"  # 1 week per request for 1-min bars
PACING_DELAY_SECONDS = 2


# Expiry schedules by product type
EXPIRY_QUARTERLY = [3, 6, 9, 12]                        # Equity index: MNQ, MES, M2K, NQ, ES
EXPIRY_BIMONTHLY_EVEN = [2, 4, 6, 8, 10, 12]            # Gold: GC, MGC
EXPIRY_MONTHLY = list(range(1, 13))                       # Crude: CL, MCL; FX: M6E

# Map symbols to their expiry schedule
SYMBOL_EXPIRY_SCHEDULE = {
    "MNQ": EXPIRY_QUARTERLY, "MES": EXPIRY_QUARTERLY, "M2K": EXPIRY_QUARTERLY,
    "MYM": EXPIRY_QUARTERLY, "NQ": EXPIRY_QUARTERLY, "ES": EXPIRY_QUARTERLY,
    "NKD": EXPIRY_QUARTERLY, "MNK": EXPIRY_QUARTERLY,
    "MGC": EXPIRY_BIMONTHLY_EVEN, "GC": EXPIRY_BIMONTHLY_EVEN,
    "MCL": EXPIRY_MONTHLY, "CL": EXPIRY_MONTHLY,
    "M6E": EXPIRY_QUARTERLY, "M6A": EXPIRY_QUARTERLY, "M6B": EXPIRY_QUARTERLY,
}


def _get_contracts_for_range(
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
    expiry_months: list[int] | None = None,
) -> list[str]:
    """
    Return contract expiry months covering the date range.

    Args:
        expiry_months: Which months have active contracts.
            Defaults to quarterly [3, 6, 9, 12] for equity index futures.
    """
    months = sorted(expiry_months or EXPIRY_QUARTERLY)

    contracts = []
    y = start_dt.year

    while True:
        for m in months:
            expiry_str = f"{y}{m:02d}"
            expiry_approx = pd.Timestamp(f"{y}-{m:02d}-15", tz="UTC")
            if expiry_approx >= start_dt - timedelta(days=30):
                contracts.append(expiry_str)
            if expiry_approx > end_dt + timedelta(days=30):
                return contracts
        y += 1
        if y > end_dt.year + 1:
            break

    return contracts


async def _fetch_futures_1min_async(
    symbol: str,
    exchange: str,
    start_date: str,
    end_date: str | None = None,
    host: str = "127.0.0.1",
    port: int = 4002,
    client_id: int = 1,
    cache_dir: str | Path = CACHE_DIR,
) -> pd.DataFrame:
    """Async implementation: download 1-min bars for any CME/COMEX/NYMEX future."""
    from ib_async import IB, Future, util

    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    cache_file = cache_path / f"{symbol}_1min_{start_date}_{end_date or 'latest'}.parquet"

    # Return cached data if available
    if cache_file.exists():
        logger.info(f"Loading cached data from {cache_file}")
        return pd.read_parquet(cache_file)

    ib = IB()
    try:
        await ib.connectAsync(host, port, clientId=client_id)
        logger.info(f"Connected to IBKR — fetching {symbol} on {exchange}")

        # Give Gateway a moment to stabilize after connect
        await asyncio.sleep(2)

        # Parse dates
        start_dt = pd.Timestamp(start_date, tz="UTC")
        end_dt = pd.Timestamp(end_date, tz="UTC") if end_date else pd.Timestamp.now("UTC")

        # Get contracts covering the date range (schedule depends on product)
        schedule = SYMBOL_EXPIRY_SCHEDULE.get(symbol, EXPIRY_QUARTERLY)
        expiry_months = _get_contracts_for_range(start_dt, end_dt, schedule)
        logger.info(f"Contracts to fetch: {expiry_months}")

        all_bars = []

        for expiry in expiry_months:
            contract = Future(
                symbol=symbol,
                lastTradeDateOrContractMonth=expiry,
                exchange=exchange,
            )
            qualified = await ib.qualifyContractsAsync(contract)
            if not qualified:
                logger.warning(f"Could not qualify {symbol} {expiry}, skipping")
                continue
            logger.info(f"Fetching {contract.localSymbol} (expiry {expiry})")

            contract_end = end_dt
            chunk_count = 0
            contract_bars = []

            while contract_end > start_dt:
                chunk_count += 1
                logger.info(
                    f"  Chunk {chunk_count}: up to "
                    f"{contract_end.strftime('%Y-%m-%d %H:%M')} UTC"
                )

                bars = await ib.reqHistoricalDataAsync(
                    contract,
                    endDateTime=contract_end.strftime("%Y%m%d %H:%M:%S") + " UTC",
                    durationStr=MAX_DURATION_PER_REQUEST,
                    barSizeSetting="1 min",
                    whatToShow="TRADES",
                    useRTH=False,
                    formatDate=2,
                )

                if not bars:
                    logger.info(f"  No more data for {contract.localSymbol}")
                    break

                df_chunk = util.df(bars)
                contract_bars.append(df_chunk)
                logger.info(
                    f"  Got {len(bars)} bars "
                    f"({bars[0].date} → {bars[-1].date})"
                )

                # Move to next chunk
                earliest_bar = pd.Timestamp(bars[0].date)
                contract_end = earliest_bar - timedelta(seconds=1)

                # Respect pacing limits
                time.sleep(PACING_DELAY_SECONDS)

            if contract_bars:
                all_bars.extend(contract_bars)

        if not all_bars:
            raise ValueError(f"No data retrieved from IBKR for {symbol}")

        # Combine and clean
        df = pd.concat(all_bars, ignore_index=True)
        df = df.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)

        # Standardize column names and index
        df = df.rename(columns={"date": "timestamp"})
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        df = df.set_index("timestamp")
        df = df[["open", "high", "low", "close", "volume"]]

        # Filter to requested range
        df = df.loc[start_dt:end_dt]

        # Cache to Parquet
        df.to_parquet(cache_file)
        logger.info(f"Cached {len(df):,} bars to {cache_file}")

        return df

    finally:
        ib.disconnect()


async def _fetch_continuous_1min_async(
    symbol: str,
    exchange: str,
    start_date: str,
    end_date: str | None = None,
    host: str = "127.0.0.1",
    port: int = 4002,
    client_id: int = 1,
    cache_dir: str | Path = CACHE_DIR,
) -> pd.DataFrame:
    """Fetch 1-min bars using IBKR continuous contract (auto-rolls front month)."""
    from ib_async import IB, ContFuture, util

    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    cache_file = cache_path / f"{symbol}_1min_{start_date}_{end_date or 'latest'}.parquet"

    if cache_file.exists():
        logger.info(f"Loading cached data from {cache_file}")
        return pd.read_parquet(cache_file)

    ib = IB()
    try:
        await ib.connectAsync(host, port, clientId=client_id)
        logger.info(f"Connected to IBKR — fetching {symbol} continuous on {exchange}")
        await asyncio.sleep(2)

        contract = ContFuture(symbol=symbol, exchange=exchange)
        qualified = await ib.qualifyContractsAsync(contract)
        if not qualified or qualified[0] is None:
            raise ValueError(f"Could not qualify continuous contract for {symbol} on {exchange}")
        logger.info(f"Qualified: {contract.localSymbol} (conId={contract.conId})")

        start_dt = pd.Timestamp(start_date, tz="UTC")
        end_dt = pd.Timestamp(end_date, tz="UTC") if end_date else pd.Timestamp.now("UTC")

        all_bars = []
        chunk_count = 0
        # ContFuture: first request uses empty endDateTime (= now), then paginate back
        use_empty_end = True

        chunk_end = end_dt
        while chunk_end > start_dt:
            chunk_count += 1
            end_str = "" if use_empty_end else chunk_end.strftime("%Y%m%d %H:%M:%S") + " UTC"
            logger.info(f"  Chunk {chunk_count}: endDateTime={'now' if use_empty_end else chunk_end.strftime('%Y-%m-%d %H:%M')} UTC")
            use_empty_end = False

            bars = await ib.reqHistoricalDataAsync(
                contract,
                endDateTime=end_str,
                durationStr=MAX_DURATION_PER_REQUEST,
                barSizeSetting="1 min",
                whatToShow="TRADES",
                useRTH=False,
                formatDate=2,
            )

            if not bars:
                logger.info("  No more data available")
                break

            df_chunk = util.df(bars)
            all_bars.append(df_chunk)
            logger.info(f"  Got {len(bars)} bars ({bars[0].date} → {bars[-1].date})")

            earliest_bar = pd.Timestamp(bars[0].date)
            chunk_end = earliest_bar - timedelta(seconds=1)
            time.sleep(PACING_DELAY_SECONDS)

        if not all_bars:
            raise ValueError(f"No data retrieved from IBKR for {symbol}")

        df = pd.concat(all_bars, ignore_index=True)
        df = df.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
        df = df.rename(columns={"date": "timestamp"})
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        df = df.set_index("timestamp")
        df = df[["open", "high", "low", "close", "volume"]]
        df = df.loc[start_dt:end_dt]

        df.to_parquet(cache_file)
        logger.info(f"Cached {len(df):,} bars to {cache_file}")
        return df

    finally:
        ib.disconnect()


def fetch_futures_1min(
    symbol: str = "MNQ",
    exchange: str = "CME",
    start_date: str = "2025-03-03",
    end_date: str | None = None,
    host: str = "127.0.0.1",
    port: int = 4002,
    client_id: int = 1,
    cache_dir: str | Path = CACHE_DIR,
    continuous: bool = False,
) -> pd.DataFrame:
    """
    Download 1-minute OHLCV bars for any CME futures symbol from IBKR.

    Requires TWS or IB Gateway running with API enabled.

    Args:
        symbol: Futures symbol (e.g., "MNQ", "MGC", "MCL", "MES").
        exchange: Exchange ("CME", "COMEX", "NYMEX").
        start_date: Start date as "YYYY-MM-DD".
        end_date: End date as "YYYY-MM-DD" (default: today).
        host: TWS/Gateway host.
        port: TWS port (7497 for TWS, 4002 for Gateway).
        client_id: IBKR client ID.
        cache_dir: Directory for Parquet cache files.
        continuous: Use continuous front-month contract (best for commodities/FX).

    Returns:
        DataFrame with columns [open, high, low, close, volume] and DatetimeIndex (UTC).
    """
    if continuous:
        return asyncio.run(
            _fetch_continuous_1min_async(
                symbol, exchange, start_date, end_date, host, port, client_id, cache_dir
            )
        )
    return asyncio.run(
        _fetch_futures_1min_async(
            symbol, exchange, start_date, end_date, host, port, client_id, cache_dir
        )
    )


# Backward-compatible alias
def fetch_mnq_1min(
    start_date: str = "2025-03-03",
    end_date: str | None = None,
    host: str = "127.0.0.1",
    port: int = 4002,
    client_id: int = 1,
    cache_dir: str | Path = CACHE_DIR,
) -> pd.DataFrame:
    """Download 1-minute MNQ bars. Wrapper around fetch_futures_1min."""
    return fetch_futures_1min("MNQ", "CME", start_date, end_date, host, port, client_id, cache_dir)


def resample(df_1min: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """
    Resample 1-minute bars to a higher timeframe.

    Args:
        df_1min: 1-minute OHLCV DataFrame with DatetimeIndex.
        timeframe: Target timeframe (e.g., "5min", "1h", "1D").

    Returns:
        Resampled OHLCV DataFrame.
    """
    # Map common aliases
    tf_map = {
        "5min": "5min",
        "5T": "5min",
        "15min": "15min",
        "1h": "1h",
        "1H": "1h",
        "4h": "4h",
        "4H": "4h",
        "1D": "1D",
        "D": "1D",
    }
    tf = tf_map.get(timeframe, timeframe)

    resampled = df_1min.resample(tf).agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }).dropna()

    return resampled


def load_data(
    symbol: str = "MNQ",
    cache_dir: str | Path = CACHE_DIR,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, pd.DataFrame]:
    """
    Load cached data and return all needed timeframes.

    Args:
        symbol: Futures symbol to load (default "MNQ").
        cache_dir: Cache directory path.
        start_date: Optional start date filter.
        end_date: Optional end date filter.

    Returns dict with keys: "1min", "5min", "1h"
    """
    cache_path = Path(cache_dir)

    # Find the most recent cache file for this symbol
    parquet_files = sorted(cache_path.glob(f"{symbol}_1min_*.parquet"))
    if not parquet_files:
        raise FileNotFoundError(
            f"No cached data found for {symbol} in {cache_path}. "
            f"Run fetch_futures_1min('{symbol}') first to download data from IBKR."
        )

    df_1min = pd.read_parquet(parquet_files[-1])

    # Filter date range if specified
    if start_date:
        df_1min = df_1min.loc[start_date:]
    if end_date:
        df_1min = df_1min.loc[:end_date]

    return {
        "1min": df_1min,
        "5min": resample(df_1min, "5min"),
        "1h": resample(df_1min, "1h"),
    }
