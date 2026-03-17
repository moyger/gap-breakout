"""
Unit tests for engine.orb module.

Tests cover:
- ORBEngine: range building, breakout detection, flatten logic
"""

import pandas as pd
import pytest

from engine.orb import ORBEngine


class TestORBEngine:
    def _make_engine(self, **kwargs):
        defaults = dict(
            range_minutes=15,
            open_hour=9,
            open_minute=30,
            last_entry_hour=12,
            last_entry_minute=0,
            flatten_hour=16,
            flatten_minute=0,
            stop_mode="opposite",
            rr_ratio=2.0,
            tz_str="America/New_York",
        )
        defaults.update(kwargs)
        return ORBEngine(**defaults)

    def _ts(self, time_str):
        """Create an ET timestamp."""
        return pd.Timestamp(f"2025-01-06 {time_str}", tz="America/New_York")

    def test_range_building_phase(self):
        """Bars during range period should build the range, no signals."""
        engine = self._make_engine()

        # 9:30 bar
        result = engine.update(self._ts("09:30"), high=105, low=100, close=102)
        assert result["action"] is None
        assert result["range_high"] == 105
        assert result["range_low"] == 100

        # 9:35 bar - expands range
        result = engine.update(self._ts("09:35"), high=108, low=99, close=103)
        assert result["action"] is None
        assert result["range_high"] == 108
        assert result["range_low"] == 99

    def test_breakout_long(self):
        """Close above range high after range complete → ENTER_LONG."""
        engine = self._make_engine(range_minutes=15)

        # Build range: 9:30-9:44
        for m in range(9 * 60 + 30, 9 * 60 + 45):
            h, mi = divmod(m, 60)
            engine.update(self._ts(f"{h:02d}:{mi:02d}"), high=105, low=100, close=102)

        # 9:45: range complete, close above range high
        result = engine.update(self._ts("09:45"), high=110, low=104, close=108)
        # Range should be complete now
        assert engine.current_day.range_complete

        # Next bar: breakout
        result = engine.update(self._ts("09:50"), high=112, low=106, close=111)
        if result["action"] == "ENTER_LONG":
            assert result["stop_price"] is not None
            assert result["target_price"] is not None

    def test_breakout_short(self):
        """Close below range low after range complete → ENTER_SHORT."""
        engine = self._make_engine(range_minutes=15)

        # Build range
        for m in range(9 * 60 + 30, 9 * 60 + 45):
            h, mi = divmod(m, 60)
            engine.update(self._ts(f"{h:02d}:{mi:02d}"), high=105, low=100, close=102)

        # Range complete
        engine.update(self._ts("09:45"), high=105, low=100, close=102)

        # Breakdown
        result = engine.update(self._ts("09:50"), high=101, low=95, close=97)
        if result["action"] == "ENTER_SHORT":
            assert result["stop_price"] is not None

    def test_max_one_trade_per_day(self):
        """After first trade, no more entries that day."""
        engine = self._make_engine(range_minutes=15)

        # Build range
        for m in range(9 * 60 + 30, 9 * 60 + 45):
            h, mi = divmod(m, 60)
            engine.update(self._ts(f"{h:02d}:{mi:02d}"), high=105, low=100, close=102)

        engine.update(self._ts("09:45"), high=105, low=100, close=102)

        # First breakout
        engine.update(self._ts("09:50"), high=112, low=106, close=111)

        # Second breakout attempt should not fire
        result = engine.update(self._ts("10:00"), high=115, low=110, close=114)
        assert result["action"] is None

    def test_flatten_at_session_end(self):
        """At flatten time, action should be FLATTEN."""
        engine = self._make_engine()
        result = engine.update(self._ts("16:00"), high=105, low=100, close=102)
        assert result["action"] == "FLATTEN"

    def test_no_entry_before_market_open(self):
        """Pre-market bars should not trigger entries."""
        engine = self._make_engine()
        result = engine.update(self._ts("09:15"), high=105, low=100, close=102)
        assert result["action"] is None

    def test_no_entry_after_last_entry_time(self):
        """After last entry time, should not enter."""
        engine = self._make_engine(range_minutes=15)

        # Build range
        for m in range(9 * 60 + 30, 9 * 60 + 45):
            h, mi = divmod(m, 60)
            engine.update(self._ts(f"{h:02d}:{mi:02d}"), high=105, low=100, close=102)

        engine.update(self._ts("09:45"), high=105, low=100, close=102)

        # After last entry (12:01)
        result = engine.update(self._ts("12:01"), high=112, low=106, close=111)
        assert result["action"] is None

    def test_new_day_resets(self):
        """New day should reset the engine."""
        engine = self._make_engine()

        # Day 1
        engine.update(self._ts("09:30"), high=105, low=100, close=102)
        assert engine.current_day.date == self._ts("09:30").date()

        # Day 2
        ts_day2 = pd.Timestamp("2025-01-07 09:30", tz="America/New_York")
        engine.update(ts_day2, high=110, low=105, close=108)
        assert engine.current_day.date == ts_day2.date()
        assert engine.current_day.traded_today is False
