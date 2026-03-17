"""
Trend Catcher — Session Filter & Flatten Logic
Implements: session window check (0830-1600 ET), session-end flatten

Parity reference: trend-catcher-strategy.pine lines 76–83, 167–170
"""

from datetime import datetime

import numpy as np
import pandas as pd
import pytz


ET = pytz.timezone("America/New_York")


def check_session(timestamp: datetime, start: str = "0830",
                  end: str = "1600", tz: str = "America/New_York") -> bool:
    """
    Check if a timestamp falls within the trading session.

    Pine Script (lines 76-83):
        cur_time = hour(ET) * 100 + minute(ET)
        in_session = cur_time >= 830 and cur_time < 1600
    """
    tz_obj = pytz.timezone(tz)

    if timestamp.tzinfo is None:
        ts_local = pytz.utc.localize(timestamp).astimezone(tz_obj)
    else:
        ts_local = timestamp.astimezone(tz_obj)

    # Exclude weekends (Sat=5, Sun=6) — crypto volume too thin
    if ts_local.weekday() >= 5:
        return False

    cur_time = ts_local.hour * 100 + ts_local.minute
    start_time = int(start)
    end_time = int(end)

    # Handle overnight sessions (e.g., 2000-0200)
    if start_time <= end_time:
        return cur_time >= start_time and cur_time < end_time
    else:
        return cur_time >= start_time or cur_time < end_time


def compute_session_series(timestamps: pd.DatetimeIndex,
                           start: str = "0830", end: str = "1600",
                           tz: str = "America/New_York") -> pd.Series:
    """
    Vectorized session check for backtesting.

    Returns boolean Series: True if bar is within session.
    """
    if timestamps.tz is None:
        ts_et = timestamps.tz_localize("UTC").tz_convert(tz)
    else:
        ts_et = timestamps.tz_convert(tz)

    cur_time = ts_et.hour * 100 + ts_et.minute
    start_time = int(start)
    end_time = int(end)

    # Exclude weekends (Sat=5, Sun=6)
    is_weekday = ts_et.dayofweek < 5

    # Handle overnight sessions (e.g., 2000-0200)
    if start_time <= end_time:
        in_session = (cur_time >= start_time) & (cur_time < end_time) & is_weekday
    else:
        in_session = ((cur_time >= start_time) | (cur_time < end_time)) & is_weekday

    return pd.Series(in_session.values, index=timestamps, name="in_session")


def should_flatten(in_session: bool, position_size: int,
                   use_sess: bool = True) -> bool:
    """
    Check if positions should be flattened at session end.

    Pine Script (lines 167-170):
        if use_sess and not in_session and strategy.position_size != 0
            strategy.close_all("Session End")
            armed_long  := false
            armed_short := false
    """
    return use_sess and not in_session and position_size != 0
