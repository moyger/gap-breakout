"""
Gap Breakout — Indicators Module
Implements: EMA, ATR (used for stop-loss calculation in gap breakout strategy)
"""

import numpy as np
import pandas as pd


def compute_ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential Moving Average matching TradingView's ta.ema."""
    return series.ewm(span=period, adjust=False).mean()


def compute_atr(high: pd.Series, low: pd.Series, close: pd.Series,
                period: int) -> pd.Series:
    """
    Average True Range using Wilder's smoothing (RMA).
    Equivalent to EWM with alpha=1/period.
    """
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    # Wilder's smoothing = EWM with alpha = 1/period
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()
