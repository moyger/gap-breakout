"""
Opening Range Breakout (ORB) — Signal Engine

Strategy logic:
1. Define the "opening range" as the high/low of the first N minutes after open
2. Enter LONG on breakout above range high
3. Enter SHORT on breakdown below range low
4. Stop loss: opposite side of range (or midpoint)
5. Target: N x range size
6. Max 1 trade per day (first breakout only)
7. Flatten at session end

Parameters:
    range_minutes: Duration of opening range (15, 30, 45, 60 min)
    open_time: Market open time (e.g., "0930" ET)
    last_entry_time: Stop entering after this time (e.g., "1200" ET)
    flatten_time: Close all positions by this time (e.g., "1555" ET)
    stop_mode: "opposite" (full range) or "mid" (half range)
    rr_ratio: Target as multiple of risk (range size or half range)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd
import pytz


@dataclass
class DailyRange:
    """Tracks the opening range for a single trading day."""
    date: object = None
    range_high: float = float('-inf')
    range_low: float = float('inf')
    range_complete: bool = False
    bars_counted: int = 0
    traded_today: bool = False
    direction: Optional[str] = None  # "long" or "short"


class ORBEngine:
    """
    Opening Range Breakout signal engine.

    Processes 1-minute bars and emits entry/exit signals.
    """

    def __init__(
        self,
        range_minutes: int = 30,
        open_hour: int = 9,
        open_minute: int = 30,
        last_entry_hour: int = 12,
        last_entry_minute: int = 0,
        flatten_hour: int = 15,
        flatten_minute: int = 55,
        stop_mode: str = "opposite",  # "opposite" or "mid"
        rr_ratio: float = 2.0,
        tz_str: str = "America/New_York",
        min_range_size: float = 0.0,
    ):
        self.range_minutes = range_minutes
        self.open_hour = open_hour
        self.open_minute = open_minute
        self.last_entry_hour = last_entry_hour
        self.last_entry_minute = last_entry_minute
        self.flatten_hour = flatten_hour
        self.flatten_minute = flatten_minute
        self.stop_mode = stop_mode
        self.rr_ratio = rr_ratio
        self.tz = pytz.timezone(tz_str)
        self.min_range_size = min_range_size

        self.current_day = DailyRange()

    def reset_day(self):
        self.current_day = DailyRange()

    def update(
        self,
        timestamp: pd.Timestamp,
        high: float,
        low: float,
        close: float,
    ) -> dict:
        """
        Process one 1-minute bar.

        Returns dict with:
            action: None, "ENTER_LONG", "ENTER_SHORT", "FLATTEN"
            stop_price: float or None
            target_price: float or None
            range_high: current range high
            range_low: current range low
            range_size: high - low of range
        """
        # Convert to ET
        if timestamp.tzinfo is None:
            ts_et = self.tz.localize(timestamp)
        else:
            ts_et = timestamp.astimezone(self.tz)

        today = ts_et.date()
        hour = ts_et.hour
        minute = ts_et.minute

        # New day reset
        if self.current_day.date != today:
            self.current_day = DailyRange(date=today)

        result = {
            "action": None,
            "stop_price": None,
            "target_price": None,
            "range_high": self.current_day.range_high if self.current_day.range_high != float('-inf') else None,
            "range_low": self.current_day.range_low if self.current_day.range_low != float('inf') else None,
            "range_size": None,
        }

        # Check flatten time
        if hour > self.flatten_hour or (hour == self.flatten_hour and minute >= self.flatten_minute):
            result["action"] = "FLATTEN"
            return result

        # Opening range building phase
        open_time_minutes = self.open_hour * 60 + self.open_minute
        bar_time_minutes = hour * 60 + minute
        range_end_minutes = open_time_minutes + self.range_minutes

        if bar_time_minutes < open_time_minutes:
            # Pre-market, skip
            return result

        if bar_time_minutes < range_end_minutes:
            # Still building the range
            self.current_day.range_high = max(self.current_day.range_high, high)
            self.current_day.range_low = min(self.current_day.range_low, low)
            self.current_day.bars_counted += 1
            result["range_high"] = self.current_day.range_high
            result["range_low"] = self.current_day.range_low
            return result

        # Range is complete
        if not self.current_day.range_complete:
            # Include this bar in range if it's the boundary bar
            if bar_time_minutes == range_end_minutes:
                self.current_day.range_high = max(self.current_day.range_high, high)
                self.current_day.range_low = min(self.current_day.range_low, low)
            self.current_day.range_complete = True

        range_high = self.current_day.range_high
        range_low = self.current_day.range_low
        range_size = range_high - range_low

        result["range_high"] = range_high
        result["range_low"] = range_low
        result["range_size"] = range_size

        # Skip if range is too narrow
        if range_size < self.min_range_size:
            return result

        # Check if past last entry time
        last_entry_minutes = self.last_entry_hour * 60 + self.last_entry_minute
        if bar_time_minutes > last_entry_minutes:
            return result

        # Already traded today — no second entry
        if self.current_day.traded_today:
            return result

        # Breakout detection
        if self.stop_mode == "opposite":
            risk = range_size
        else:  # "mid"
            risk = range_size / 2.0

        if close > range_high:
            # Breakout long
            self.current_day.traded_today = True
            self.current_day.direction = "long"
            if self.stop_mode == "opposite":
                stop = range_low
            else:
                stop = (range_high + range_low) / 2.0
            target = close + risk * self.rr_ratio
            result["action"] = "ENTER_LONG"
            result["stop_price"] = stop
            result["target_price"] = target

        elif close < range_low:
            # Breakdown short
            self.current_day.traded_today = True
            self.current_day.direction = "short"
            if self.stop_mode == "opposite":
                stop = range_high
            else:
                stop = (range_high + range_low) / 2.0
            target = close - risk * self.rr_ratio
            result["action"] = "ENTER_SHORT"
            result["stop_price"] = stop
            result["target_price"] = target

        return result


# ---------------------------------------------------------------------------
# Base-Hit ORB Tracker (for strategy_base_hit)
# ---------------------------------------------------------------------------

@dataclass
class BaseHitOpeningRange:
    """Tracks the opening range for the base-hit strategy."""
    date: object = None
    high: float = float("-inf")
    low: float = float("inf")
    is_complete: bool = False
    breakout_traded: bool = False

    @property
    def range_size(self) -> float:
        if self.high == float("-inf") or self.low == float("inf"):
            return 0.0
        return self.high - self.low

    @property
    def is_valid(self) -> bool:
        return self.high > float("-inf") and self.low < float("inf")


class BaseHitORBTracker:
    """
    Lightweight ORB tracker for the base-hit strategy.

    Detects breakouts beyond the opening range with:
    - Buffer points above/below range
    - Strong/weak close confirmation
    - Range size min/max filters
    - One trade per day max
    """

    def __init__(
        self,
        or_start: str = "0930",
        or_end: str = "0945",
        cutoff: str = "1030",
        min_range: float = 10.0,
        max_range: float = 30.0,
        buffer_points: float = 2.0,
        tz: str = "America/New_York",
    ):
        self.or_start = int(or_start)
        self.or_end = int(or_end)
        self.cutoff = int(cutoff)
        self.min_range = min_range
        self.max_range = max_range
        self.buffer_points = buffer_points
        self.tz = pytz.timezone(tz)
        self._current_range = BaseHitOpeningRange()

    def reset(self):
        self._current_range = BaseHitOpeningRange()

    @property
    def current_range(self) -> BaseHitOpeningRange:
        return self._current_range

    def _to_et(self, timestamp):
        if timestamp.tzinfo is None:
            ts_et = pytz.utc.localize(timestamp).astimezone(self.tz)
        else:
            ts_et = timestamp.astimezone(self.tz)
        return ts_et

    def update(self, timestamp, open_: float, high: float, low: float,
               close: float) -> tuple[bool, bool]:
        """
        Process one bar. Returns (breakout_long, breakout_short).
        """
        ts_et = self._to_et(timestamp)
        et_time = ts_et.hour * 100 + ts_et.minute
        et_date = ts_et.date()

        if self._current_range.date != et_date:
            self._current_range = BaseHitOpeningRange(date=et_date)

        orng = self._current_range

        # Phase 1: OR Window
        if et_time >= self.or_start and et_time < self.or_end:
            orng.high = max(orng.high, high)
            orng.low = min(orng.low, low)
            return False, False

        if et_time >= self.or_end and not orng.is_complete:
            orng.is_complete = True

        if orng.breakout_traded or not orng.is_complete or not orng.is_valid:
            return False, False

        if et_time >= self.cutoff:
            return False, False

        rng = orng.range_size
        if rng < self.min_range or rng > self.max_range:
            return False, False

        # Phase 2: Breakout detection
        breakout_long = False
        breakout_short = False

        bar_range = high - low
        if bar_range <= 0:
            return False, False

        close_position = (close - low) / bar_range

        if close > orng.high + self.buffer_points and close_position >= 0.70:
            breakout_long = True

        if close < orng.low - self.buffer_points and close_position <= 0.30:
            breakout_short = True

        if breakout_long or breakout_short:
            orng.breakout_traded = True

        return breakout_long, breakout_short


def compute_orb_signals(
    timestamps: pd.DatetimeIndex,
    open_: pd.Series,
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    or_start: str = "0930",
    or_end: str = "0945",
    cutoff: str = "1030",
    min_range: float = 10.0,
    max_range: float = 30.0,
    buffer_points: float = 2.0,
    tz: str = "America/New_York",
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """
    Vectorized ORB signal generation for backtesting.

    Returns (orb_long, orb_short, or_range_size) as Series.
    """
    import numpy as np

    tracker = BaseHitORBTracker(
        or_start=or_start, or_end=or_end, cutoff=cutoff,
        min_range=min_range, max_range=max_range,
        buffer_points=buffer_points, tz=tz,
    )

    n = len(close)
    long_signals = np.zeros(n, dtype=bool)
    short_signals = np.zeros(n, dtype=bool)
    range_sizes = np.zeros(n, dtype=np.float64)

    for i in range(n):
        ts = timestamps[i]
        if isinstance(ts, pd.Timestamp):
            ts = ts.to_pydatetime()

        bl, bs = tracker.update(
            timestamp=ts,
            open_=float(open_.iloc[i]),
            high=float(high.iloc[i]),
            low=float(low.iloc[i]),
            close=float(close.iloc[i]),
        )
        long_signals[i] = bl
        short_signals[i] = bs
        range_sizes[i] = tracker.current_range.range_size

    idx = close.index
    return (
        pd.Series(long_signals, index=idx, name="orb_long"),
        pd.Series(short_signals, index=idx, name="orb_short"),
        pd.Series(range_sizes, index=idx, name="or_range_size"),
    )
