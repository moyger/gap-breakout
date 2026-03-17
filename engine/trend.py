"""
Trend Catcher — Trend State Machine
Implements: trend direction (+1/-1), tc_line, switch detection

Parity reference: trend-catcher-strategy.pine lines 64–70
"""

import numpy as np
import pandas as pd


def compute_trend(src: pd.Series, trail_up: pd.Series,
                  trail_dn: pd.Series) -> pd.Series:
    """
    Trend state machine: +1 (bullish) or -1 (bearish).

    Uses previous bar's trailing band values for comparison.

    Pine Script (lines 64-65):
        var int trend = 1
        trend := src > trail_dn[1] ? 1 : src < trail_up[1] ? -1 : trend[1]
    """
    n = len(src)
    trend = np.empty(n, dtype=np.int8)

    src_vals = src.values
    trail_up_vals = trail_up.values
    trail_dn_vals = trail_dn.values

    trend[0] = 1  # Default initial trend is bullish

    for i in range(1, n):
        if src_vals[i] > trail_dn_vals[i - 1]:
            trend[i] = 1
        elif src_vals[i] < trail_up_vals[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]

    return pd.Series(trend, index=src.index, name="trend")


def compute_tc_line(trail_up: pd.Series, trail_dn: pd.Series,
                    trend: pd.Series) -> pd.Series:
    """
    The visible trend catcher line: trail_up when bullish, trail_dn when bearish.

    Pine Script (line 67):
        tc_line = trend == 1 ? trail_up : trail_dn
    """
    return pd.Series(
        np.where(trend.values == 1, trail_up.values, trail_dn.values),
        index=trend.index,
        name="tc_line",
    )


def detect_switches(trend: pd.Series) -> tuple[pd.Series, pd.Series]:
    """
    Detect trend switch signals.

    Pine Script (lines 69-70):
        switch_bull = trend == 1 and trend[1] == -1
        switch_bear = trend == -1 and trend[1] == 1
    """
    trend_vals = trend.values
    prev_trend = np.roll(trend_vals, 1)
    prev_trend[0] = trend_vals[0]  # No switch on first bar

    switch_bull = pd.Series(
        (trend_vals == 1) & (prev_trend == -1),
        index=trend.index,
        name="switch_bull",
    )
    switch_bear = pd.Series(
        (trend_vals == -1) & (prev_trend == 1),
        index=trend.index,
        name="switch_bear",
    )
    return switch_bull, switch_bear
