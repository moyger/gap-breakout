"""
Gap Detection Engine — Mabe Gap Breakout

Core logic:
1. Gap% = (Open_today - Close_yesterday) / Close_yesterday
2. RVOL = volume_current / avg_volume_same_window_over_N_days
3. Filter: |Gap%| >= threshold AND RVOL >= threshold AND price > floor
"""

from __future__ import annotations

import pandas as pd
import numpy as np


def compute_gap_pct(open_today: float, close_yesterday: float) -> float:
    """
    Compute gap percentage.

    Gap% = (Open_today - Close_yesterday) / Close_yesterday * 100
    """
    if close_yesterday == 0:
        return 0.0
    return (open_today - close_yesterday) / close_yesterday * 100.0


def compute_gap_series(df: pd.DataFrame) -> pd.Series:
    """
    Compute daily gap % for a DataFrame with daily OHLCV bars.

    Expects columns: 'open', 'close' (or OHLCV index-aligned daily bars).
    Returns a Series of gap percentages indexed by date.
    """
    prev_close = df["close"].shift(1)
    gap_pct = (df["open"] - prev_close) / prev_close * 100.0
    return gap_pct


def compute_rvol(
    volume: float,
    hist_volumes: pd.Series,
    lookback_days: int = 10,
) -> float:
    """
    Compute Relative Volume (RVOL).

    RVOL = current_volume / average_volume_over_lookback_days

    Args:
        volume: Current bar/period volume.
        hist_volumes: Historical volume series (last N days of same time window).
        lookback_days: Number of days to average.
    """
    if len(hist_volumes) == 0:
        return 0.0
    avg_vol = hist_volumes.tail(lookback_days).mean()
    if avg_vol == 0:
        return 0.0
    return volume / avg_vol


def compute_rvol_daily(df: pd.DataFrame, lookback_days: int = 10) -> pd.Series:
    """
    Compute daily RVOL as rolling ratio of volume to N-day average.

    Args:
        df: DataFrame with 'volume' column, daily frequency.
        lookback_days: Rolling window for average volume.

    Returns:
        Series of RVOL values.
    """
    avg_volume = df["volume"].rolling(window=lookback_days).mean().shift(1)
    rvol = df["volume"] / avg_volume
    return rvol


def compute_rvol_intraday(
    df_intraday: pd.DataFrame,
    current_time: pd.Timestamp,
    lookback_days: int = 10,
    tz: str = "America/New_York",
) -> float:
    """
    Compute RVOL for a specific intraday time window.

    Compares current volume to the average volume at the same time-of-day
    over the last N trading days.

    Args:
        df_intraday: Intraday DataFrame with 'volume' column and DatetimeIndex.
        current_time: The current bar timestamp.
        lookback_days: Number of historical days to average.
        tz: Timezone for time-of-day comparison.
    """
    if df_intraday.index.tz is None:
        idx = df_intraday.index.tz_localize("UTC").tz_convert(tz)
    else:
        idx = df_intraday.index.tz_convert(tz)

    target_time = current_time.time()
    current_date = current_time.date()

    # Get volume at same time of day over past N days
    same_time_mask = (idx.time == target_time) & (idx.date < current_date)
    hist_vols = df_intraday.loc[same_time_mask, "volume"].tail(lookback_days)

    if len(hist_vols) == 0:
        return 0.0

    avg_vol = hist_vols.mean()
    if avg_vol == 0:
        return 0.0

    current_vol = df_intraday.loc[
        (idx.time == target_time) & (idx.date == current_date), "volume"
    ]
    if len(current_vol) == 0:
        return 0.0

    return float(current_vol.iloc[0] / avg_vol)


def filter_gap_candidates(
    df: pd.DataFrame,
    gap_threshold_pct: float = 3.5,
    rvol_threshold: float = 2.0,
    price_floor: float = 5.0,
    rvol_lookback: int = 10,
) -> pd.DataFrame:
    """
    Filter a daily OHLCV DataFrame for gap candidates meeting Mabe criteria.

    Args:
        df: Daily OHLCV DataFrame with columns: open, high, low, close, volume.
        gap_threshold_pct: Minimum absolute gap % (default 3.5%).
        rvol_threshold: Minimum RVOL (default 2.0).
        price_floor: Minimum stock price (default $5).
        rvol_lookback: Days for RVOL average (default 10).

    Returns:
        Filtered DataFrame with added columns: gap_pct, rvol, gap_direction.
    """
    result = df.copy()
    result["gap_pct"] = compute_gap_series(result)
    result["rvol"] = compute_rvol_daily(result, lookback_days=rvol_lookback)

    # Direction
    result["gap_direction"] = np.where(result["gap_pct"] > 0, "UP", "DOWN")

    # Apply filters
    mask = (
        (result["gap_pct"].abs() >= gap_threshold_pct)
        & (result["rvol"] >= rvol_threshold)
        & (result["close"].shift(1) >= price_floor)  # prev close >= floor
    )

    return result.loc[mask].copy()


def scan_universe(
    tickers: list[str],
    daily_data: dict[str, pd.DataFrame],
    date: str | pd.Timestamp,
    gap_threshold_pct: float = 3.5,
    rvol_threshold: float = 2.0,
    price_floor: float = 5.0,
    rvol_lookback: int = 10,
    top_n: int = 5,
) -> pd.DataFrame:
    """
    Scan a universe of tickers for gap candidates on a given date.

    Args:
        tickers: List of ticker symbols.
        daily_data: Dict mapping ticker -> daily OHLCV DataFrame.
        date: Target date to scan.
        gap_threshold_pct: Minimum gap %.
        rvol_threshold: Minimum RVOL.
        price_floor: Minimum price.
        rvol_lookback: RVOL lookback days.
        top_n: Number of top candidates to return.

    Returns:
        DataFrame of top gap candidates sorted by |gap_pct| descending.
    """
    date = pd.Timestamp(date)
    candidates = []

    for ticker in tickers:
        df = daily_data.get(ticker)
        if df is None or len(df) < rvol_lookback + 2:
            continue

        # Compute gap and RVOL for the target date
        gap_pct_series = compute_gap_series(df)
        rvol_series = compute_rvol_daily(df, lookback_days=rvol_lookback)

        # Find the row for the target date
        if date in df.index:
            idx = date
        else:
            # Find nearest date
            mask = df.index.normalize() == date.normalize()
            if not mask.any():
                continue
            idx = df.index[mask][0]

        gap_pct = gap_pct_series.get(idx, None)
        rvol = rvol_series.get(idx, None)
        prev_close = df["close"].shift(1).get(idx, None)
        open_price = df["open"].get(idx, None)

        if gap_pct is None or rvol is None or prev_close is None:
            continue

        # Apply filters
        if (
            abs(gap_pct) >= gap_threshold_pct
            and rvol >= rvol_threshold
            and prev_close >= price_floor
        ):
            candidates.append({
                "ticker": ticker,
                "date": idx,
                "open": open_price,
                "prev_close": prev_close,
                "gap_pct": round(gap_pct, 2),
                "rvol": round(rvol, 2),
                "direction": "UP" if gap_pct > 0 else "DOWN",
                "volume": df["volume"].get(idx, 0),
            })

    if not candidates:
        return pd.DataFrame()

    result = pd.DataFrame(candidates)
    result = result.sort_values("gap_pct", key=abs, ascending=False)
    return result.head(top_n).reset_index(drop=True)


def build_gap_calendar(
    tickers: list[str],
    daily_data: dict[str, pd.DataFrame],
    gap_threshold_pct: float = 3.5,
    rvol_threshold: float = 2.0,
    price_floor: float = 5.0,
    rvol_lookback: int = 10,
    top_n_per_day: int = 5,
    rank_by: str = "gap_pct",
) -> tuple[dict, set[str]]:
    """
    Build a gap calendar: for each trading date, which tickers qualify.

    Iterates all trading dates across the daily data and identifies
    gap candidates per day. Used by the portfolio backtester to gate
    ORB entries — no gap qualification = no trade.

    Args:
        tickers: List of ticker symbols.
        daily_data: Dict mapping ticker -> daily OHLCV DataFrame.
        gap_threshold_pct: Minimum absolute gap %.
        rvol_threshold: Minimum RVOL.
        price_floor: Minimum stock price.
        rvol_lookback: Days for RVOL average.
        top_n_per_day: Max candidates per day.
        rank_by: Sort key — "gap_pct" or "rvol".

    Returns:
        Tuple of:
          - gap_calendar: dict[date, list[dict]] where each dict has
            ticker, gap_pct, rvol, direction, rank
          - qualifying_tickers: set of all tickers that appear at least once
    """
    # Precompute gap% and RVOL series for each ticker
    precomputed = {}
    for ticker in tickers:
        df = daily_data.get(ticker)
        if df is None or len(df) < rvol_lookback + 2:
            continue
        gap_pct_series = compute_gap_series(df)
        rvol_series = compute_rvol_daily(df, lookback_days=rvol_lookback)
        precomputed[ticker] = {
            "df": df,
            "gap_pct": gap_pct_series,
            "rvol": rvol_series,
        }

    # Collect all unique trading dates across all tickers
    all_dates = set()
    for ticker, data in precomputed.items():
        all_dates.update(data["df"].index.normalize().unique())
    all_dates = sorted(all_dates)

    gap_calendar = {}
    qualifying_tickers = set()

    for date in all_dates:
        candidates = []

        for ticker, data in precomputed.items():
            df = data["df"]
            gap_series = data["gap_pct"]
            rvol_series = data["rvol"]

            # Find matching row for this date
            mask = df.index.normalize() == date
            if not mask.any():
                continue
            idx = df.index[mask][0]

            gap_pct = gap_series.get(idx, None)
            rvol = rvol_series.get(idx, None)
            prev_close = df["close"].shift(1).get(idx, None)

            if gap_pct is None or rvol is None or prev_close is None:
                continue
            if np.isnan(gap_pct) or np.isnan(rvol):
                continue

            if (
                abs(gap_pct) >= gap_threshold_pct
                and rvol >= rvol_threshold
                and prev_close >= price_floor
            ):
                candidates.append({
                    "ticker": ticker,
                    "gap_pct": round(float(gap_pct), 2),
                    "rvol": round(float(rvol), 2),
                    "direction": "UP" if gap_pct > 0 else "DOWN",
                })

        if candidates:
            # Rank by chosen metric
            sort_key = "gap_pct" if rank_by == "gap_pct" else "rvol"
            candidates.sort(
                key=lambda c: abs(c[sort_key]) if sort_key == "gap_pct" else c[sort_key],
                reverse=True,
            )
            # Assign rank and trim
            for i, c in enumerate(candidates[:top_n_per_day]):
                c["rank"] = i + 1

            gap_calendar[date.date()] = candidates[:top_n_per_day]
            for c in candidates[:top_n_per_day]:
                qualifying_tickers.add(c["ticker"])

    return gap_calendar, qualifying_tickers
