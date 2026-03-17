"""
Unit tests for engine.indicators module.

Tests cover:
- compute_ema: matches pandas ewm
- compute_atr: True Range calculation and Wilder's smoothing
"""

import numpy as np
import pandas as pd
import pytest

from engine.indicators import (
    compute_ema,
    compute_atr,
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
