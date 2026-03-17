"""
Unit tests for engine.regime module.

Tests cover:
- compute_regime: uptrend, downtrend, ranging detection
- Output length matches input
"""

import numpy as np
import pandas as pd
import pytest

from engine.regime import compute_regime


class TestComputeRegimeUptrend:
    """Steadily rising prices should be classified as uptrend."""

    def test_uptrend_detected(self):
        close = pd.Series(
            [100 + i * 2 for i in range(100)],
            index=pd.date_range("2025-01-01", periods=100, freq="h", tz="UTC"),
        )
        regime = compute_regime(close, sma_period=20, slope_period=10)
        assert regime.iloc[-1] == 1, "Should detect uptrend"


class TestComputeRegimeDowntrend:
    """Steadily falling prices should be classified as downtrend."""

    def test_downtrend_detected(self):
        close = pd.Series(
            [300 - i * 2 for i in range(100)],
            index=pd.date_range("2025-01-01", periods=100, freq="h", tz="UTC"),
        )
        regime = compute_regime(close, sma_period=20, slope_period=10)
        assert regime.iloc[-1] == -1, "Should detect downtrend"


class TestComputeRegimeRanging:
    """Flat/oscillating prices should be classified as ranging."""

    def test_ranging_detected(self):
        close = pd.Series(
            [100 + np.sin(i / 5) * 0.5 for i in range(100)],
            index=pd.date_range("2025-01-01", periods=100, freq="h", tz="UTC"),
        )
        regime = compute_regime(close, sma_period=20, slope_period=10)
        assert regime.iloc[-1] == 0, "Should detect ranging"


class TestComputeRegimeOutputShape:
    """Output series should match input length."""

    def test_output_length_matches_input(self):
        close = pd.Series(
            [100 + i for i in range(50)],
            index=pd.date_range("2025-01-01", periods=50, freq="h", tz="UTC"),
        )
        regime = compute_regime(close)
        assert len(regime) == len(close)

    def test_output_values_in_expected_range(self):
        close = pd.Series(
            [100 + i for i in range(100)],
            index=pd.date_range("2025-01-01", periods=100, freq="h", tz="UTC"),
        )
        regime = compute_regime(close)
        assert set(regime.unique()).issubset({-1, 0, 1})
