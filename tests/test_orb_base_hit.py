"""
Unit tests for engine.orb — BaseHitORBTracker and compute_orb_signals.

Tests cover:
- Opening range accumulation during OR window
- Range size filtering (min/max)
- Breakout detection with buffer and close position
- One-trade-per-day limit
- Cutoff time enforcement
- Day reset behavior
"""

from datetime import datetime

import numpy as np
import pandas as pd
import pytz
import pytest

from engine.orb import BaseHitORBTracker, BaseHitOpeningRange, compute_orb_signals


ET = pytz.timezone("America/New_York")


def _ts(hour, minute, date="2025-01-06"):
    """Create a UTC timestamp from ET hour/minute."""
    dt_et = ET.localize(datetime.strptime(f"{date} {hour:02d}:{minute:02d}", "%Y-%m-%d %H:%M"))
    return dt_et.astimezone(pytz.utc)


# ---------------------------------------------------------------------------
# BaseHitOpeningRange
# ---------------------------------------------------------------------------

class TestBaseHitOpeningRange:
    def test_default_invalid(self):
        orng = BaseHitOpeningRange()
        assert not orng.is_valid
        assert orng.range_size == 0.0

    def test_valid_after_prices(self):
        orng = BaseHitOpeningRange(high=20010.0, low=19990.0)
        assert orng.is_valid
        assert orng.range_size == pytest.approx(20.0)


# ---------------------------------------------------------------------------
# BaseHitORBTracker
# ---------------------------------------------------------------------------

class TestBaseHitORBTracker:
    def _make_tracker(self, **kwargs):
        defaults = dict(
            or_start="0930", or_end="0945", cutoff="1030",
            min_range=10.0, max_range=30.0, buffer_points=2.0,
        )
        defaults.update(kwargs)
        return BaseHitORBTracker(**defaults)

    def test_or_window_accumulates(self):
        """Bars during 9:30-9:45 should build the opening range."""
        tracker = self._make_tracker()

        # Bar at 9:30 ET
        bl, bs = tracker.update(_ts(9, 30), 20000, 20010, 19995, 20005)
        assert not bl and not bs
        assert tracker.current_range.high == 20010.0
        assert tracker.current_range.low == 19995.0

        # Bar at 9:33 ET — widens range
        bl, bs = tracker.update(_ts(9, 33), 20000, 20015, 19990, 20008)
        assert not bl and not bs
        assert tracker.current_range.high == 20015.0
        assert tracker.current_range.low == 19990.0
        assert not tracker.current_range.is_complete

    def test_or_completes_after_window(self):
        """Range should be marked complete after 9:45."""
        tracker = self._make_tracker()

        tracker.update(_ts(9, 30), 20000, 20015, 19990, 20005)
        tracker.update(_ts(9, 33), 20000, 20015, 19990, 20005)

        # Bar at 9:45 — OR window closed
        tracker.update(_ts(9, 45), 20005, 20008, 20002, 20006)
        assert tracker.current_range.is_complete

    def test_breakout_long_detected(self):
        """Close above OR high + buffer with strong close → long signal."""
        tracker = self._make_tracker()

        # Build OR: high=20015, low=19990, range=25pts
        tracker.update(_ts(9, 30), 20000, 20015, 19990, 20005)

        # Breakout bar at 9:48: close above 20015+2=20017, strong close
        # Bar: open=20016, high=20020, low=20014, close=20019
        # close_position = (20019-20014)/(20020-20014) = 5/6 = 0.833 > 0.70
        bl, bs = tracker.update(_ts(9, 48), 20016, 20020, 20014, 20019)
        assert bl == True
        assert bs == False

    def test_breakout_short_detected(self):
        """Close below OR low - buffer with weak close → short signal."""
        tracker = self._make_tracker()

        # Build OR: high=20015, low=19990, range=25pts
        tracker.update(_ts(9, 30), 20000, 20015, 19990, 20005)

        # Breakdown bar at 9:48: close below 19990-2=19988, weak close
        # Bar: open=19989, high=19992, low=19985, close=19986
        # close_position = (19986-19985)/(19992-19985) = 1/7 = 0.143 < 0.30
        bl, bs = tracker.update(_ts(9, 48), 19989, 19992, 19985, 19986)
        assert bl == False
        assert bs == True

    def test_one_trade_per_day(self):
        """After a breakout, no more signals for the day."""
        tracker = self._make_tracker()

        tracker.update(_ts(9, 30), 20000, 20015, 19990, 20005)

        # First breakout
        bl, bs = tracker.update(_ts(9, 48), 20016, 20020, 20014, 20019)
        assert bl == True

        # Second attempt — should be blocked
        bl2, bs2 = tracker.update(_ts(9, 51), 20020, 20025, 20018, 20024)
        assert bl2 == False and bs2 == False

    def test_cutoff_enforced(self):
        """No breakout signals after cutoff time."""
        tracker = self._make_tracker()

        tracker.update(_ts(9, 30), 20000, 20015, 19990, 20005)

        # Bar at 10:30 — past cutoff
        bl, bs = tracker.update(_ts(10, 30), 20016, 20020, 20014, 20019)
        assert not bl and not bs

    def test_range_too_small_filtered(self):
        """Range below min_range should not produce signals."""
        tracker = self._make_tracker(min_range=10.0)

        # Build OR: high=20005, low=20000, range=5pts < 10
        tracker.update(_ts(9, 30), 20002, 20005, 20000, 20003)

        bl, bs = tracker.update(_ts(9, 48), 20008, 20010, 20006, 20009)
        assert not bl and not bs

    def test_range_too_large_filtered(self):
        """Range above max_range should not produce signals."""
        tracker = self._make_tracker(max_range=30.0)

        # Build OR: high=20035, low=20000, range=35pts > 30
        tracker.update(_ts(9, 30), 20010, 20035, 20000, 20020)

        bl, bs = tracker.update(_ts(9, 48), 20038, 20040, 20036, 20039)
        assert not bl and not bs

    def test_day_reset(self):
        """New day should reset the tracker."""
        tracker = self._make_tracker()

        # Day 1
        tracker.update(_ts(9, 30, "2025-01-06"), 20000, 20015, 19990, 20005)
        tracker.update(_ts(9, 48, "2025-01-06"), 20016, 20020, 20014, 20019)
        assert tracker.current_range.breakout_traded

        # Day 2 — should reset
        tracker.update(_ts(9, 30, "2025-01-07"), 20050, 20065, 20040, 20055)
        assert not tracker.current_range.breakout_traded
        assert tracker.current_range.date == datetime(2025, 1, 7).date()

    def test_no_breakout_without_strong_close(self):
        """Breakout above range but weak close → no signal."""
        tracker = self._make_tracker()

        # Build OR: high=20015, low=19990
        tracker.update(_ts(9, 30), 20000, 20015, 19990, 20005)

        # Bar closes above range but in lower part of bar range
        # open=20016, high=20025, low=20014, close=20016
        # close_position = (20016-20014)/(20025-20014) = 2/11 = 0.18 < 0.70
        bl, bs = tracker.update(_ts(9, 48), 20016, 20025, 20014, 20016)
        assert not bl


# ---------------------------------------------------------------------------
# compute_orb_signals (vectorized)
# ---------------------------------------------------------------------------

class TestComputeORBSignals:
    def test_output_shape(self):
        """Output should match input length."""
        n = 20
        idx = pd.date_range("2025-01-06 14:30", periods=n, freq="3min", tz="UTC")
        close = pd.Series([20000.0] * n, index=idx)
        high = close + 5
        low = close - 5
        open_ = close + 1

        orb_long, orb_short, rng = compute_orb_signals(
            idx, open_, high, low, close,
        )
        assert len(orb_long) == n
        assert len(orb_short) == n
        assert len(rng) == n
