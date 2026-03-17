"""
Unit tests for engine.indicators module.

Tests cover:
- compute_ema: matches pandas ewm
- compute_dema: 2*ema1 - ema2 identity
- compute_atr: True Range calculation and Wilder's smoothing
- compute_trailing_bands: ratchet-up behaviour and reset on cross-below
- compute_vwap: daily reset at day boundary
"""

import numpy as np
import pandas as pd
import pytest

from engine.indicators import (
    compute_ema,
    compute_dema,
    compute_atr,
    compute_trailing_bands,
    compute_vwap,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_close_series(values, freq="h"):
    """Build a pd.Series with a DatetimeIndex from a list of floats."""
    idx = pd.date_range("2025-01-06 09:00", periods=len(values), freq=freq,
                        tz="America/New_York")
    return pd.Series(values, index=idx, dtype=np.float64, name="close")


# ---------------------------------------------------------------------------
# EMA
# ---------------------------------------------------------------------------

class TestComputeEMA:
    """compute_ema must match pandas ewm(span, adjust=False)."""

    def test_compute_ema_matches_pandas_ewm(self):
        close = _make_close_series([100, 102, 101, 105, 103, 108, 107, 110, 109, 112])
        period = 5
        result = compute_ema(close, period)
        expected = close.ewm(span=period, adjust=False).mean()
        pd.testing.assert_series_equal(result, expected, check_names=False)

    def test_compute_ema_period_1(self):
        """EMA with period=1 should equal the raw series."""
        close = _make_close_series([50, 55, 60, 45, 70])
        result = compute_ema(close, period=1)
        pd.testing.assert_series_equal(result, close, check_names=False)

    def test_compute_ema_constant_series(self):
        """EMA of a constant series is the constant itself."""
        close = _make_close_series([42.0] * 20)
        result = compute_ema(close, period=10)
        np.testing.assert_allclose(result.values, 42.0, atol=1e-12)


# ---------------------------------------------------------------------------
# DEMA
# ---------------------------------------------------------------------------

class TestComputeDEMA:
    """compute_dema must satisfy DEMA = 2 * ema1 - ema2."""

    def test_compute_dema_formula(self):
        close = _make_close_series(
            [100, 102, 101, 105, 103, 108, 107, 110, 109, 112, 115, 113]
        )
        period = 5
        result = compute_dema(close, period)

        # Manual calculation
        ema1 = close.ewm(span=period, adjust=False).mean()
        ema2 = ema1.ewm(span=period, adjust=False).mean()
        expected = 2.0 * ema1 - ema2

        pd.testing.assert_series_equal(result, expected, check_names=False)

    def test_compute_dema_reduces_lag(self):
        """DEMA should respond faster to a step change than a plain EMA."""
        values = [100.0] * 10 + [200.0] * 10
        close = _make_close_series(values)
        period = 5

        ema = compute_ema(close, period)
        dema = compute_dema(close, period)

        # At the bar right after the jump (index 10), DEMA should be
        # closer to 200 than the plain EMA.
        jump_bar = 10
        assert dema.iloc[jump_bar] > ema.iloc[jump_bar], (
            "DEMA should lead the EMA on a step change"
        )

    def test_compute_dema_constant_series(self):
        """DEMA of a constant series equals that constant."""
        close = _make_close_series([75.0] * 15)
        result = compute_dema(close, period=5)
        np.testing.assert_allclose(result.values, 75.0, atol=1e-12)


# ---------------------------------------------------------------------------
# ATR
# ---------------------------------------------------------------------------

class TestComputeATR:
    """compute_atr must compute True Range then apply Wilder's smoothing."""

    def _make_ohlc(self, n=20):
        """Generate synthetic OHLC data with known TR values."""
        np.random.seed(42)
        close_prev = 100.0
        opens, highs, lows, closes = [], [], [], []
        for _ in range(n):
            o = close_prev + np.random.uniform(-1, 1)
            h = o + np.random.uniform(0.5, 3.0)
            l = o - np.random.uniform(0.5, 3.0)
            c = np.random.uniform(l, h)
            opens.append(o)
            highs.append(h)
            lows.append(l)
            closes.append(c)
            close_prev = c
        idx = pd.date_range("2025-01-06 09:00", periods=n, freq="h",
                            tz="America/New_York")
        return (pd.Series(highs, index=idx, dtype=np.float64),
                pd.Series(lows, index=idx, dtype=np.float64),
                pd.Series(closes, index=idx, dtype=np.float64))

    def test_compute_atr_true_range(self):
        """ATR at period=1 should equal the True Range itself."""
        high, low, close = self._make_ohlc(10)
        atr = compute_atr(high, low, close, period=1)

        prev_close = close.shift(1)
        tr = pd.concat([
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ], axis=1).max(axis=1)

        # With alpha=1 (period=1), ewm is just the raw value
        pd.testing.assert_series_equal(atr, tr.ewm(alpha=1.0, adjust=False).mean(),
                                       check_names=False)

    def test_compute_atr_wilders_smoothing(self):
        """ATR with period=14 should use alpha=1/14 Wilder's smoothing."""
        high, low, close = self._make_ohlc(50)
        period = 14
        atr = compute_atr(high, low, close, period)

        prev_close = close.shift(1)
        tr = pd.concat([
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ], axis=1).max(axis=1)
        expected = tr.ewm(alpha=1.0 / period, adjust=False).mean()

        pd.testing.assert_series_equal(atr, expected, check_names=False)

    def test_compute_atr_positive(self):
        """ATR values should always be non-negative."""
        high, low, close = self._make_ohlc(30)
        atr = compute_atr(high, low, close, period=10)
        assert (atr >= 0).all(), "ATR should never be negative"


# ---------------------------------------------------------------------------
# Trailing Bands
# ---------------------------------------------------------------------------

class TestTrailingBands:
    """compute_trailing_bands ratchet and reset behaviour."""

    def _make_uptrend_data(self):
        """Create data where src stays above trail_up (steady uptrend)."""
        # Steadily rising source, constant ATR
        n = 10
        src_vals = [100 + 5 * i for i in range(n)]
        atr_vals = [2.0] * n
        idx = pd.date_range("2025-01-06 09:00", periods=n, freq="h",
                            tz="America/New_York")
        src = pd.Series(src_vals, index=idx, dtype=np.float64)
        atr = pd.Series(atr_vals, index=idx, dtype=np.float64)
        return src, atr

    def test_trailing_bands_ratchet_up(self):
        """trail_up should only increase while src stays above trail_up."""
        src, atr = self._make_uptrend_data()
        mult = 1.0
        trail_up, trail_dn = compute_trailing_bands(src, atr, mult)

        # In a steady uptrend where src always stays above trail_up,
        # trail_up should be non-decreasing.
        for i in range(2, len(trail_up)):
            assert trail_up.iloc[i] >= trail_up.iloc[i - 1], (
                f"trail_up should ratchet up at bar {i}: "
                f"got {trail_up.iloc[i]} < {trail_up.iloc[i-1]}"
            )

    def test_trailing_bands_reset(self):
        """trail_up should reset to up_band when src crosses below trail_up."""
        # Create data: uptrend followed by a sharp drop below trail_up
        n = 10
        # Rise for 6 bars, then crash to ensure src < trail_up[prev]
        src_vals = [100.0, 105.0, 110.0, 115.0, 120.0, 125.0,
                    90.0, 95.0, 100.0, 105.0]
        atr_vals = [5.0] * n
        idx = pd.date_range("2025-01-06 09:00", periods=n, freq="h",
                            tz="America/New_York")
        src = pd.Series(src_vals, index=idx, dtype=np.float64)
        atr = pd.Series(atr_vals, index=idx, dtype=np.float64)
        mult = 1.0

        trail_up, _ = compute_trailing_bands(src, atr, mult)

        # At bar 6 (index 6, src=90): src[5]=125 > trail_up[5], so ratchet
        # But at bar 7 (index 7): src[6]=90 < trail_up[6], so RESET
        up_band_7 = src_vals[7] - atr_vals[7] * mult  # 95 - 5 = 90
        assert trail_up.iloc[7] == pytest.approx(up_band_7), (
            f"trail_up should reset to up_band after src crosses below; "
            f"expected {up_band_7}, got {trail_up.iloc[7]}"
        )

    def test_trailing_bands_dn_ratchets_down(self):
        """trail_dn should ratchet down in a downtrend (src < trail_dn)."""
        n = 10
        src_vals = [100 - 5 * i for i in range(n)]  # 100, 95, 90, ...
        atr_vals = [2.0] * n
        idx = pd.date_range("2025-01-06 09:00", periods=n, freq="h",
                            tz="America/New_York")
        src = pd.Series(src_vals, index=idx, dtype=np.float64)
        atr = pd.Series(atr_vals, index=idx, dtype=np.float64)
        mult = 1.0

        _, trail_dn = compute_trailing_bands(src, atr, mult)

        for i in range(2, len(trail_dn)):
            assert trail_dn.iloc[i] <= trail_dn.iloc[i - 1], (
                f"trail_dn should ratchet down at bar {i}: "
                f"got {trail_dn.iloc[i]} > {trail_dn.iloc[i-1]}"
            )

    def test_trailing_bands_first_bar_initialization(self):
        """First bar of trail_up/trail_dn matches up_band/dn_band."""
        src_vals = [100.0, 105.0, 110.0]
        atr_vals = [3.0, 3.0, 3.0]
        idx = pd.date_range("2025-01-06 09:00", periods=3, freq="h",
                            tz="America/New_York")
        src = pd.Series(src_vals, index=idx, dtype=np.float64)
        atr = pd.Series(atr_vals, index=idx, dtype=np.float64)
        mult = 2.0

        trail_up, trail_dn = compute_trailing_bands(src, atr, mult)

        expected_up_0 = src_vals[0] - atr_vals[0] * mult  # 100 - 6 = 94
        expected_dn_0 = src_vals[0] + atr_vals[0] * mult  # 100 + 6 = 106
        assert trail_up.iloc[0] == pytest.approx(expected_up_0)
        assert trail_dn.iloc[0] == pytest.approx(expected_dn_0)


# ---------------------------------------------------------------------------
# VWAP
# ---------------------------------------------------------------------------

class TestVWAP:
    """compute_vwap daily-anchored reset."""

    def _make_intraday_data(self):
        """Create 2 days of 5-minute bar data."""
        # Day 1: 4 bars, Day 2: 4 bars
        timestamps = pd.DatetimeIndex([
            "2025-01-06 14:00", "2025-01-06 15:00",
            "2025-01-06 16:00", "2025-01-06 17:00",
            "2025-01-07 14:00", "2025-01-07 15:00",
            "2025-01-07 16:00", "2025-01-07 17:00",
        ], tz="UTC")

        high   = pd.Series([102, 104, 103, 105, 110, 112, 111, 113],
                           index=timestamps, dtype=np.float64)
        low    = pd.Series([ 98, 100,  99, 101, 106, 108, 107, 109],
                           index=timestamps, dtype=np.float64)
        close  = pd.Series([100, 102, 101, 103, 108, 110, 109, 111],
                           index=timestamps, dtype=np.float64)
        volume = pd.Series([1000, 2000, 1500, 1800, 2500, 3000, 2000, 2200],
                           index=timestamps, dtype=np.float64)
        return high, low, close, volume, timestamps

    def test_vwap_daily_reset(self):
        """VWAP should reset at the start of each new trading day (ET)."""
        high, low, close, volume, timestamps = self._make_intraday_data()
        vwap = compute_vwap(high, low, close, volume, timestamps)

        # Day 2 starts at index 4.  The VWAP at index 4 should be
        # just the typical price of bar 4 (since cum_vol resets).
        tp_bar4 = (high.iloc[4] + low.iloc[4] + close.iloc[4]) / 3.0
        assert vwap.iloc[4] == pytest.approx(tp_bar4), (
            "VWAP should reset at the day boundary"
        )

    def test_vwap_cumulative_within_day(self):
        """Within a single day, VWAP should be cumulative TP*Vol / Vol."""
        high, low, close, volume, timestamps = self._make_intraday_data()
        vwap = compute_vwap(high, low, close, volume, timestamps)

        # Check bar 1 (second bar of day 1)
        tp_0 = (high.iloc[0] + low.iloc[0] + close.iloc[0]) / 3.0
        tp_1 = (high.iloc[1] + low.iloc[1] + close.iloc[1]) / 3.0
        expected = (tp_0 * volume.iloc[0] + tp_1 * volume.iloc[1]) / \
                   (volume.iloc[0] + volume.iloc[1])
        assert vwap.iloc[1] == pytest.approx(expected), (
            "VWAP should be cumulative within a day"
        )

    def test_vwap_first_bar_equals_typical_price(self):
        """VWAP at the first bar of each day equals the typical price."""
        high, low, close, volume, timestamps = self._make_intraday_data()
        vwap = compute_vwap(high, low, close, volume, timestamps)

        tp_0 = (high.iloc[0] + low.iloc[0] + close.iloc[0]) / 3.0
        assert vwap.iloc[0] == pytest.approx(tp_0)

    def test_vwap_length(self):
        """VWAP output length should match input length."""
        high, low, close, volume, timestamps = self._make_intraday_data()
        vwap = compute_vwap(high, low, close, volume, timestamps)
        assert len(vwap) == len(close)
