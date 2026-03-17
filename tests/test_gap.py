"""
Unit tests for engine.gap module.

Tests cover:
- compute_gap_pct: basic gap calculation
- compute_gap_series: vectorized gap calculation
- compute_rvol_daily: rolling RVOL
- filter_gap_candidates: Mabe criteria filtering
"""

import numpy as np
import pandas as pd
import pytest

from engine.gap import (
    compute_gap_pct,
    compute_gap_series,
    compute_rvol_daily,
    filter_gap_candidates,
)


class TestComputeGapPct:
    def test_positive_gap(self):
        # Open 110, prev close 100 → +10%
        assert compute_gap_pct(110.0, 100.0) == pytest.approx(10.0)

    def test_negative_gap(self):
        # Open 90, prev close 100 → -10%
        assert compute_gap_pct(90.0, 100.0) == pytest.approx(-10.0)

    def test_zero_gap(self):
        assert compute_gap_pct(100.0, 100.0) == pytest.approx(0.0)

    def test_zero_prev_close(self):
        assert compute_gap_pct(100.0, 0.0) == 0.0


class TestComputeGapSeries:
    def test_basic_series(self):
        dates = pd.date_range("2025-01-06", periods=5, freq="B")
        df = pd.DataFrame({
            "open": [100, 105, 95, 110, 100],
            "close": [102, 98, 100, 108, 105],
        }, index=dates)
        gaps = compute_gap_series(df)

        assert len(gaps) == 5
        assert pd.isna(gaps.iloc[0])  # No prev close for first bar
        # Day 2: open=105, prev_close=102 → (105-102)/102 * 100
        assert gaps.iloc[1] == pytest.approx((105 - 102) / 102 * 100, rel=1e-6)

    def test_output_length_matches_input(self):
        dates = pd.date_range("2025-01-06", periods=10, freq="B")
        df = pd.DataFrame({
            "open": np.random.uniform(90, 110, 10),
            "close": np.random.uniform(90, 110, 10),
        }, index=dates)
        gaps = compute_gap_series(df)
        assert len(gaps) == len(df)


class TestComputeRvolDaily:
    def test_basic_rvol(self):
        dates = pd.date_range("2025-01-06", periods=15, freq="B")
        volumes = [1000] * 10 + [3000, 1000, 1000, 5000, 1000]
        df = pd.DataFrame({"volume": volumes}, index=dates)
        rvol = compute_rvol_daily(df, lookback_days=10)

        # At index 10: volume=3000, avg of prev 10 = 1000 → rvol = 3.0
        assert rvol.iloc[10] == pytest.approx(3.0)

    def test_first_bars_are_nan(self):
        dates = pd.date_range("2025-01-06", periods=5, freq="B")
        df = pd.DataFrame({"volume": [1000, 2000, 3000, 4000, 5000]}, index=dates)
        rvol = compute_rvol_daily(df, lookback_days=10)
        # Not enough history → NaN
        assert pd.isna(rvol.iloc[0])


class TestFilterGapCandidates:
    def _make_daily_df(self):
        """Create synthetic daily data with known gap days."""
        dates = pd.date_range("2025-01-06", periods=20, freq="B")
        np.random.seed(42)
        closes = [100.0]
        for _ in range(19):
            closes.append(closes[-1] + np.random.uniform(-2, 2))

        opens = closes.copy()
        # Insert a big gap on day 15
        opens[15] = closes[14] * 1.05  # +5% gap

        df = pd.DataFrame({
            "open": opens,
            "high": [o + 2 for o in opens],
            "low": [o - 2 for o in opens],
            "close": closes,
            "volume": [1000] * 12 + [3000] + [1000] * 3 + [5000] + [1000] * 3,
        }, index=dates)
        return df

    def test_filters_by_gap_threshold(self):
        df = self._make_daily_df()
        result = filter_gap_candidates(
            df, gap_threshold_pct=3.5, rvol_threshold=0.0, price_floor=0.0
        )
        # All returned rows should have |gap_pct| >= 3.5
        if len(result) > 0:
            assert (result["gap_pct"].abs() >= 3.5).all()

    def test_filters_by_rvol(self):
        df = self._make_daily_df()
        result = filter_gap_candidates(
            df, gap_threshold_pct=0.0, rvol_threshold=2.0, price_floor=0.0
        )
        if len(result) > 0:
            assert (result["rvol"] >= 2.0).all()

    def test_adds_direction_column(self):
        df = self._make_daily_df()
        result = filter_gap_candidates(
            df, gap_threshold_pct=0.0, rvol_threshold=0.0, price_floor=0.0
        )
        if len(result) > 0:
            assert "gap_direction" in result.columns
            assert set(result["gap_direction"].unique()).issubset({"UP", "DOWN"})
