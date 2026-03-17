"""
Trend Catcher — Lower Timeframe Pullback Detection
Implements: 5-min candle color detection within 1H bar windows

Parity reference: trend-catcher-strategy.pine lines 122–139
"""

import pandas as pd


def detect_pullbacks(
    ohlcv_ltf: pd.DataFrame,
    ohlcv_htf: pd.DataFrame,
) -> tuple[pd.Series, pd.Series]:
    """
    For each higher-timeframe (1H) bar, check if any lower-timeframe (5-min)
    candle within it was a pullback candle.

    - has_red_pb: at least one LTF candle where close < open (red = pullback for longs)
    - has_green_pb: at least one LTF candle where close > open (green = pullback for shorts)

    Pine Script (lines 123-139):
        ltf_reds   = request.security_lower_tf(syminfo.tickerid, pb_tf, close < open)
        ltf_greens = request.security_lower_tf(syminfo.tickerid, pb_tf, close > open)
        has_red_pb = any red candle in array
        has_green_pb = any green candle in array

    Args:
        ohlcv_ltf: Lower timeframe DataFrame with columns [open, high, low, close, volume]
                   and DatetimeIndex.
        ohlcv_htf: Higher timeframe DataFrame with DatetimeIndex.
                   Each bar's timestamp represents the bar open time.

    Returns:
        (has_red_pb, has_green_pb): Boolean Series aligned to HTF index.
    """
    # Determine candle color on LTF
    ltf_is_red = ohlcv_ltf["close"] < ohlcv_ltf["open"]
    ltf_is_green = ohlcv_ltf["close"] > ohlcv_ltf["open"]

    # Build HTF bar windows: each bar spans from its timestamp to the next bar's timestamp
    htf_times = ohlcv_htf.index
    has_red = []
    has_green = []

    for i in range(len(htf_times)):
        bar_start = htf_times[i]
        bar_end = htf_times[i + 1] if i + 1 < len(htf_times) else \
            bar_start + (htf_times[i] - htf_times[i - 1]) if i > 0 else \
            bar_start + pd.Timedelta(hours=1)

        # Select LTF bars within this HTF bar window
        mask = (ohlcv_ltf.index >= bar_start) & (ohlcv_ltf.index < bar_end)

        has_red.append(ltf_is_red[mask].any() if mask.any() else False)
        has_green.append(ltf_is_green[mask].any() if mask.any() else False)

    return (
        pd.Series(has_red, index=htf_times, name="has_red_pb"),
        pd.Series(has_green, index=htf_times, name="has_green_pb"),
    )


def detect_pullbacks_from_1min(
    ohlcv_1min: pd.DataFrame,
    htf_index: pd.DatetimeIndex,
    resample_tf: str = "5min",
) -> tuple[pd.Series, pd.Series]:
    """
    Convenience function: resample 1-min data to the pullback timeframe,
    then detect pullbacks against the higher timeframe bars.

    Args:
        ohlcv_1min: 1-minute OHLCV DataFrame.
        htf_index: Higher timeframe DatetimeIndex to align results to.
        resample_tf: Target pullback timeframe (default "5min").
    """
    # Resample 1-min to pullback timeframe
    ohlcv_ltf = ohlcv_1min.resample(resample_tf).agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }).dropna()

    # Create a minimal HTF dataframe for the window-based detection
    ohlcv_htf = pd.DataFrame(index=htf_index)

    return detect_pullbacks(ohlcv_ltf, ohlcv_htf)
