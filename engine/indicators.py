"""
Trend Catcher — Indicators Module
Implements: DEMA smoothing, ATR, trailing bands (ratchet), VWAP

Parity reference: trend-catcher-strategy.pine lines 36–58
"""

import numpy as np
import pandas as pd


def compute_ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential Moving Average matching TradingView's ta.ema."""
    return series.ewm(span=period, adjust=False).mean()


def compute_dema(close: pd.Series, period: int) -> pd.Series:
    """
    Double Exponential Moving Average (DEMA) used as smoothed source.

    Pine Script (lines 36-38):
        ema1 = ta.ema(close, tc_smooth)
        ema2 = ta.ema(ema1, tc_smooth)
        src  = 2.0 * ema1 - ema2
    """
    ema1 = compute_ema(close, period)
    ema2 = compute_ema(ema1, period)
    return 2.0 * ema1 - ema2


def compute_atr(high: pd.Series, low: pd.Series, close: pd.Series,
                period: int) -> pd.Series:
    """
    Average True Range matching TradingView's ta.atr.
    Uses Wilder's smoothing (RMA) which is equivalent to EWM with alpha=1/period.

    Pine Script (line 44):
        atr = ta.atr(tc_len)
    """
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    # Wilder's smoothing = EWM with alpha = 1/period
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()


def compute_trailing_bands(src: pd.Series, atr: pd.Series,
                           mult: float) -> tuple[pd.Series, pd.Series]:
    """
    ATR trailing bands with ratchet logic.

    trail_up only moves up while src stays above it (bullish trail).
    trail_dn only moves down while src stays below it (bearish trail).
    On crossover, the band resets.

    This is iterative — cannot be vectorized because each value depends
    on the previous bar's state.

    Pine Script (lines 46-52):
        up_band = src - atr * tc_mult
        dn_band = src + atr * tc_mult
        trail_up := na(trail_up[1]) ? up_band : (src[1] > trail_up[1] ? max(up_band, trail_up[1]) : up_band)
        trail_dn := na(trail_dn[1]) ? dn_band : (src[1] < trail_dn[1] ? min(dn_band, trail_dn[1]) : dn_band)
    """
    n = len(src)
    up_band = src - atr * mult
    dn_band = src + atr * mult

    trail_up = np.empty(n, dtype=np.float64)
    trail_dn = np.empty(n, dtype=np.float64)

    src_vals = src.values
    up_vals = up_band.values
    dn_vals = dn_band.values

    # First bar: initialize
    trail_up[0] = up_vals[0]
    trail_dn[0] = dn_vals[0]

    for i in range(1, n):
        # trail_up ratchets up while src[i-1] > trail_up[i-1]
        if src_vals[i - 1] > trail_up[i - 1]:
            trail_up[i] = max(up_vals[i], trail_up[i - 1])
        else:
            trail_up[i] = up_vals[i]

        # trail_dn ratchets down while src[i-1] < trail_dn[i-1]
        if src_vals[i - 1] < trail_dn[i - 1]:
            trail_dn[i] = min(dn_vals[i], trail_dn[i - 1])
        else:
            trail_dn[i] = dn_vals[i]

    return (
        pd.Series(trail_up, index=src.index, name="trail_up"),
        pd.Series(trail_dn, index=src.index, name="trail_dn"),
    )


def compute_vwap(high: pd.Series, low: pd.Series, close: pd.Series,
                 volume: pd.Series, timestamps: pd.DatetimeIndex,
                 tz: str = "America/New_York") -> pd.Series:
    """
    Daily-anchored VWAP. Resets cumulative values at the start of each trading day.

    Should be computed on the same timeframe as the chart (e.g. 1H bars for a 1H strategy).

    Pine Script (line 58):
        vwap_val = ta.vwap(hlc3, timeframe.change("D"))
    """
    typical_price = (high + low + close) / 3.0

    # Convert to ET for day boundary detection
    ts_et = timestamps.tz_convert(tz) if timestamps.tz is not None else \
        timestamps.tz_localize("UTC").tz_convert(tz)
    dates = ts_et.date

    cum_tp_vol = np.empty(len(close), dtype=np.float64)
    cum_vol = np.empty(len(close), dtype=np.float64)
    vwap = np.empty(len(close), dtype=np.float64)

    tp_vals = typical_price.values
    vol_vals = volume.values

    running_tp_vol = 0.0
    running_vol = 0.0
    prev_date = None

    for i in range(len(close)):
        current_date = dates[i]
        if current_date != prev_date:
            running_tp_vol = 0.0
            running_vol = 0.0
            prev_date = current_date

        running_tp_vol += tp_vals[i] * vol_vals[i]
        running_vol += vol_vals[i]

        cum_tp_vol[i] = running_tp_vol
        cum_vol[i] = running_vol
        vwap[i] = running_tp_vol / running_vol if running_vol > 0 else np.nan

    return pd.Series(vwap, index=close.index, name="vwap")
