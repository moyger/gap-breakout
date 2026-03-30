"""
Base-Hit Alpha — VWAP Mean Reversion Module
Implements: RSI, VWAP deviation, VWAP standard deviation bands,
reversal bar detection, volume confirmation.

Strategy: Fade overextensions from VWAP when RSI shows exhaustion
and a reversal candle confirms the turn. Target 10-20 NQ points.
"""

import numpy as np
import pandas as pd


def compute_rsi(close: pd.Series, period: int = 8) -> pd.Series:
    """
    Relative Strength Index using Wilder's smoothing (RMA).

    Matches TradingView's ta.rsi() which uses RMA (alpha=1/period).
    Short period (8) is used for mean-reversion timing on 3-min bars.
    """
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
    rs = avg_gain / avg_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi.name = "rsi"
    return rsi


def compute_vwap_deviation(close: pd.Series, vwap: pd.Series) -> pd.Series:
    """
    Distance from VWAP in points (positive = above, negative = below).
    """
    dev = close - vwap
    dev.name = "vwap_deviation"
    return dev


def compute_vwap_bands(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    timestamps: pd.DatetimeIndex,
    num_std: float = 2.0,
    tz: str = "America/New_York",
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """
    VWAP with standard deviation bands, reset daily.

    Returns (vwap, upper_band, lower_band).
    Upper/lower bands are vwap +/- num_std * rolling std of (price - vwap).
    """
    typical_price = (high + low + close) / 3.0

    ts_et = timestamps.tz_convert(tz) if timestamps.tz is not None else \
        timestamps.tz_localize("UTC").tz_convert(tz)
    dates = ts_et.date

    n = len(close)
    vwap = np.empty(n, dtype=np.float64)
    upper = np.empty(n, dtype=np.float64)
    lower = np.empty(n, dtype=np.float64)

    tp_vals = typical_price.values
    vol_vals = volume.values

    running_tp_vol = 0.0
    running_vol = 0.0
    running_tp2_vol = 0.0  # For variance calculation
    prev_date = None

    for i in range(n):
        current_date = dates[i]
        if current_date != prev_date:
            running_tp_vol = 0.0
            running_vol = 0.0
            running_tp2_vol = 0.0
            prev_date = current_date

        running_tp_vol += tp_vals[i] * vol_vals[i]
        running_tp2_vol += tp_vals[i] ** 2 * vol_vals[i]
        running_vol += vol_vals[i]

        if running_vol > 0:
            vwap[i] = running_tp_vol / running_vol
            # Variance = E[X^2] - E[X]^2
            variance = max(0.0, running_tp2_vol / running_vol - vwap[i] ** 2)
            std = variance ** 0.5
            upper[i] = vwap[i] + num_std * std
            lower[i] = vwap[i] - num_std * std
        else:
            vwap[i] = np.nan
            upper[i] = np.nan
            lower[i] = np.nan

    idx = close.index
    return (
        pd.Series(vwap, index=idx, name="vwap"),
        pd.Series(upper, index=idx, name="vwap_upper"),
        pd.Series(lower, index=idx, name="vwap_lower"),
    )


def detect_reversal_bar(
    open_: pd.Series,
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
) -> tuple[pd.Series, pd.Series]:
    """
    Detect bullish and bearish reversal candles.

    Bullish reversal: current bar closes above previous bar's high
    (price was pushed down but buyers took over).

    Bearish reversal: current bar closes below previous bar's low
    (price was pushed up but sellers took over).

    Returns (bullish_reversal, bearish_reversal) as boolean Series.
    """
    prev_high = high.shift(1)
    prev_low = low.shift(1)

    bullish = close > prev_high
    bearish = close < prev_low

    bullish.name = "bullish_reversal"
    bearish.name = "bearish_reversal"
    return bullish, bearish


def compute_volume_confirmation(
    volume: pd.Series,
    lookback: int = 20,
    threshold: float = 1.2,
) -> pd.Series:
    """
    Check if current volume exceeds threshold * rolling average.

    Volume spikes on reversal bars validate institutional participation.
    """
    vol_ma = volume.rolling(lookback, min_periods=1).mean()
    confirmed = volume >= (vol_ma * threshold)
    confirmed.name = "volume_confirmed"
    return confirmed


def generate_vwap_reversion_signals(
    open_: pd.Series,
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    vwap: pd.Series,
    deviation_threshold: float = 15.0,
    rsi_period: int = 8,
    rsi_oversold: float = 25.0,
    rsi_overbought: float = 75.0,
    require_reversal: bool = True,
    volume_lookback: int = 20,
    volume_mult: float = 1.2,
    require_volume: bool = True,
) -> tuple[pd.Series, pd.Series]:
    """
    Generate VWAP mean reversion entry signals.

    LONG signal: price is deviation_threshold below VWAP, RSI oversold,
    bullish reversal bar, volume confirmation.

    SHORT signal: price is deviation_threshold above VWAP, RSI overbought,
    bearish reversal bar, volume confirmation.

    Returns (signal_long, signal_short) as boolean Series.
    """
    rsi = compute_rsi(close, rsi_period)
    deviation = compute_vwap_deviation(close, vwap)
    bull_rev, bear_rev = detect_reversal_bar(open_, high, low, close)
    vol_ok = compute_volume_confirmation(volume, volume_lookback, volume_mult)

    # Long: price far below VWAP + RSI oversold + reversal + volume
    long_dev = deviation <= -deviation_threshold
    long_rsi = rsi <= rsi_oversold
    long_rev = bull_rev if require_reversal else True
    long_vol = vol_ok if require_volume else True

    signal_long = long_dev & long_rsi & long_rev & long_vol

    # Short: price far above VWAP + RSI overbought + reversal + volume
    short_dev = deviation >= deviation_threshold
    short_rsi = rsi >= rsi_overbought
    short_rev = bear_rev if require_reversal else True
    short_vol = vol_ok if require_volume else True

    signal_short = short_dev & short_rsi & short_rev & short_vol

    signal_long.name = "vwap_rev_long"
    signal_short.name = "vwap_rev_short"
    return signal_long, signal_short
