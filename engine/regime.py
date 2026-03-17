"""
Trend Catcher — Regime Detection
Implements: Higher-timeframe directional regime for trade filtering.

Regime is determined by the slope of SMA(50) on 1H close data.
Matches the method used in the validation suite (Section G).

Regime values:
    +1 = trending up (SMA slope > up_threshold)
    -1 = trending down (SMA slope < dn_threshold)
     0 = ranging (slope between thresholds)
"""

import numpy as np
import pandas as pd


def compute_regime(
    close: pd.Series,
    sma_period: int = 50,
    slope_period: int = 10,
    up_threshold: float = 0.002,
    dn_threshold: float = -0.002,
) -> pd.Series:
    """
    Classify each bar into a directional regime based on SMA slope.

    Args:
        close: 1H close price series.
        sma_period: SMA lookback period (50 = ~2 trading days on 1H).
        slope_period: Number of bars to measure slope over.
        up_threshold: Slope above this = uptrend.
        dn_threshold: Slope below this = downtrend.

    Returns:
        pd.Series with values: +1 (uptrend), -1 (downtrend), 0 (ranging).
    """
    sma = close.rolling(sma_period, min_periods=1).mean()
    slope = sma.diff(slope_period) / sma.shift(slope_period)

    regime = pd.Series(0, index=close.index, name="regime", dtype=np.int8)
    regime[slope > up_threshold] = 1
    regime[slope < dn_threshold] = -1

    return regime
