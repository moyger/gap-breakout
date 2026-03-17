"""
Trend Catcher — Backtrader Strategy Class
THE integration point: wires all engine, filter, and risk modules into
a Backtrader strategy for backtesting.

Processing order (must match Pine Script exactly):
1. Compute indicators (DEMA, ATR, bands, VWAP)
2. Compute trend + switches
3. Submit deferred SL/TP from previous bar's entry (Pine defers strategy.exit)
4. Update armed state machine (arm, expire, cancel)
5. Check entry conditions + execute entries (market order only; SL/TP deferred)
6. Session flatten (AFTER entries, per Pine lines 167-170)
7. Trailing stop management

Parity reference: trend-catcher-strategy.pine (full file)
"""

import backtrader as bt
import numpy as np
import pandas as pd

from engine.indicators import compute_dema, compute_atr, compute_trailing_bands, compute_vwap
from engine.trend import compute_trend, detect_switches
from engine.signals import ArmedStateMachine, check_entry_conditions
from engine.session import check_session, should_flatten
from engine.pullback import detect_pullbacks
from engine.regime import compute_regime


class TrendCatcherStrategy(bt.Strategy):
    """
    Backtrader implementation of the Trend Catcher strategy.

    Data feeds:
        - datas[0]: 1H bars (primary)
        - datas[1]: 5-min bars (for pullback detection)

    CRITICAL: Indicators are precomputed in start() from the FULL dataset,
    not incrementally in next(). This avoids the stale-data bug where
    precomputing during next() only captures bars seen so far.
    """

    params = (
        # Trend Catcher core
        ("tc_len", 14),
        ("tc_mult", 1.0),
        ("tc_smooth", 5),
        # Filters
        ("use_vwap", True),
        ("use_sess", True),
        ("sess_start", "0830"),
        ("sess_end", "1600"),
        ("sess_tz", "America/New_York"),
        # Entry
        ("max_wait", 10),
        # Risk
        ("sl_mode", "ATR"),
        ("sl_atr_mult", 2.5),
        ("sl_fixed", 200.0),
        ("rr_ratio", 2.0),
        ("use_trail", False),
        # Instrument
        ("point_value", 2.0),
        ("qty", 1),
        # Volume filter (off by default for MNQ backward compat)
        ("use_vol_filter", False),
        ("vol_ma_period", 50),
        ("vol_threshold", 1.0),
        # Regime filter: block longs in downtrend
        ("use_regime", False),
        ("regime_sma_period", 50),
        ("regime_slope_period", 10),
        ("regime_up_threshold", 0.002),
        ("regime_dn_threshold", -0.002),
        # Kill switch: stop trading when DD from peak exceeds threshold
        ("max_dd_pct", 0),  # 0 = disabled, e.g. 10.0 = stop at 10% DD
    )

    def __init__(self):
        # References to data feeds
        self.data_1h = self.datas[0]
        self.data_5min = self.datas[1] if len(self.datas) > 1 else None

        # State machine
        self.armed_sm = ArmedStateMachine()

        # Trade tracking
        self.trade_sl = None
        self.trade_tp = None
        self.trade_risk = None
        self.reached_1r = False
        self.entry_price = None
        self.entry_direction = None  # "long" or "short"

        # Deferred SL/TP bracket: submitted on the NEXT bar after entry.
        # Pine's strategy.exit() is first evaluated on the bar AFTER the entry
        # bar. Without deferral, Backtrader COC mode processes SL/TP against
        # the entry bar's OHLC, causing instant SL fills (26% of trades).
        self._pending_bracket = None

        # Multi-timeframe deduplication guard
        # When both 1H and 5-min feeds are present, next() is called once
        # per 5-min bar (~12x per 1H bar). We must only process strategy
        # logic when the 1H bar index actually advances.
        self._last_1h_idx = -1

        # Precomputed indicator storage (populated in start())
        self._src = None
        self._atr = None
        self._trail_up = None
        self._trail_dn = None
        self._trend = None
        self._switch_bull = None
        self._switch_bear = None
        self._vwap = None
        self._in_session = None
        self._has_red_pb = None
        self._has_green_pb = None
        self._vol_ok = None
        self._regime = None
        self._total_bars = 0

        # Kill switch state
        self._peak_equity = None
        self._killed = False

    def start(self):
        """
        Called once after all data is loaded but before iteration begins.
        Precompute ALL indicators on the FULL dataset.

        FIX for CRITICAL-3: Previously precomputed during next() which only
        had partial data, causing the rest of the backtest to be skipped.
        """
        self._precompute_indicators()

    def _extract_series(self, data_feed, field):
        """Extract a full series from a Backtrader data feed's underlying buffer."""
        arr = getattr(data_feed, field).array
        return list(arr)

    def _precompute_indicators(self):
        """
        Precompute all indicator series from the FULL loaded data.
        Called once in start() after all data is available.
        """
        # Extract full 1H data from Backtrader's internal arrays
        n = len(self.data_1h.close.array)
        self._total_bars = n

        dates_1h = [bt.num2date(self.data_1h.datetime.array[i])
                     for i in range(n)]
        idx_1h = pd.DatetimeIndex(dates_1h, tz="UTC")

        close_1h = pd.Series(list(self.data_1h.close.array), index=idx_1h)
        high_1h = pd.Series(list(self.data_1h.high.array), index=idx_1h)
        low_1h = pd.Series(list(self.data_1h.low.array), index=idx_1h)
        vol_1h = pd.Series(list(self.data_1h.volume.array), index=idx_1h)

        # DEMA smoothed source
        self._src = compute_dema(close_1h, self.p.tc_smooth)

        # ATR
        self._atr = compute_atr(high_1h, low_1h, close_1h, self.p.tc_len)

        # Trailing bands
        self._trail_up, self._trail_dn = compute_trailing_bands(
            self._src, self._atr, self.p.tc_mult
        )

        # Trend state
        self._trend = compute_trend(self._src, self._trail_up, self._trail_dn)
        self._switch_bull, self._switch_bear = detect_switches(self._trend)

        # Session filter
        self._in_session = pd.Series(
            [check_session(ts, self.p.sess_start, self.p.sess_end, self.p.sess_tz)
             for ts in idx_1h],
            index=idx_1h,
        )

        # VWAP — always compute on 1H bars (matches Pine's ta.vwap on chart TF)
        # Pine's timeframe.change("D") only anchors the daily reset, it does NOT
        # downsample to lower timeframes.
        self._vwap = compute_vwap(high_1h, low_1h, close_1h, vol_1h, idx_1h)

        # Pullback detection — uses 5-min data if available
        if self.data_5min is not None and len(self.data_5min.close.array) > 0:
            n5 = len(self.data_5min.close.array)
            dates_5min = [bt.num2date(self.data_5min.datetime.array[i])
                          for i in range(n5)]
            idx_5min = pd.DatetimeIndex(dates_5min, tz="UTC")

            df_5min = pd.DataFrame({
                "open": list(self.data_5min.open.array),
                "high": list(self.data_5min.high.array),
                "low": list(self.data_5min.low.array),
                "close": list(self.data_5min.close.array),
                "volume": list(self.data_5min.volume.array),
            }, index=idx_5min)

            df_1h = pd.DataFrame(index=idx_1h)
            self._has_red_pb, self._has_green_pb = detect_pullbacks(df_5min, df_1h)
        else:
            # Fallback: no pullback filter (always armed)
            self._has_red_pb = pd.Series(True, index=idx_1h)
            self._has_green_pb = pd.Series(True, index=idx_1h)

        # Volume filter: only enter when volume >= threshold * MA
        if self.p.use_vol_filter:
            vol_ma = vol_1h.rolling(self.p.vol_ma_period, min_periods=1).mean()
            self._vol_ok = vol_1h >= (vol_ma * self.p.vol_threshold)
        else:
            self._vol_ok = pd.Series(True, index=idx_1h)

        # Regime filter: SMA slope-based directional bias
        if self.p.use_regime:
            self._regime = compute_regime(
                close_1h,
                sma_period=self.p.regime_sma_period,
                slope_period=self.p.regime_slope_period,
                up_threshold=self.p.regime_up_threshold,
                dn_threshold=self.p.regime_dn_threshold,
            )
        else:
            self._regime = pd.Series(0, index=idx_1h, dtype="int8")

    def next(self):
        """
        Process one 1H bar. Order matches Pine Script exactly:
        1. Read precomputed indicators
        2. Submit deferred SL/TP from previous bar's entry
        3. Update armed state machine
        4. Check entry conditions + execute (market only; SL/TP deferred)
        5. Session flatten (AFTER entries)
        6. Trailing stop management

        FIX for CRITICAL-5 (multi-timeframe dedup): When both 1H and 5-min
        feeds are loaded, Backtrader calls next() once per 5-min bar (~12
        times per 1H bar). We guard against re-processing the same 1H bar
        by tracking _last_1h_idx. Without this guard the strategy re-enters
        on every 5-min tick within the same 1H candle, causing order
        cascades (entry fills, SL triggers, re-entry, repeat).
        """
        idx = len(self.data_1h) - 1
        if idx >= self._total_bars:
            return

        # --- Multi-timeframe dedup: only act on NEW 1H bars ---
        if idx == self._last_1h_idx:
            return
        self._last_1h_idx = idx

        # --- Kill switch: stop new entries when DD exceeds threshold ---
        if self.p.max_dd_pct > 0:
            equity = self.broker.getvalue()
            if self._peak_equity is None:
                self._peak_equity = equity
            elif equity > self._peak_equity:
                self._peak_equity = equity

            dd_pct = (self._peak_equity - equity) / self._peak_equity * 100
            if dd_pct >= self.p.max_dd_pct:
                if not self._killed:
                    self._killed = True
                # Close any open position and stop trading
                if self.position.size != 0:
                    self.close()
                    self._pending_bracket = None
                return

        # --- Read precomputed values ---
        switch_bull = bool(self._switch_bull.iloc[idx])
        switch_bear = bool(self._switch_bear.iloc[idx])
        in_session = bool(self._in_session.iloc[idx])
        atr_val = float(self._atr.iloc[idx])
        close_val = float(self.data_1h.close[0])
        high_val = float(self.data_1h.high[0])
        low_val = float(self.data_1h.low[0])
        vwap_val = float(self._vwap.iloc[idx]) if not pd.isna(self._vwap.iloc[idx]) else close_val
        has_red_pb = bool(self._has_red_pb.iloc[idx])
        has_green_pb = bool(self._has_green_pb.iloc[idx])
        vol_ok = bool(self._vol_ok.iloc[idx])
        regime_val = int(self._regime.iloc[idx])

        # --- Submit deferred SL/TP from previous bar's entry ---
        # Pine's strategy.exit() is first evaluated on the NEXT bar after
        # the entry bar. We replicate this by storing SL/TP prices on entry
        # and submitting the actual Stop/Limit orders one bar later.
        if self._pending_bracket is not None:
            if self.position.size != 0:
                pb = self._pending_bracket
                if pb["direction"] == "long":
                    self.sell(size=pb["qty"], exectype=bt.Order.Stop,
                              price=pb["sl_price"])
                    self.sell(size=pb["qty"], exectype=bt.Order.Limit,
                              price=pb["tp_price"])
                else:
                    self.buy(size=pb["qty"], exectype=bt.Order.Stop,
                             price=pb["sl_price"])
                    self.buy(size=pb["qty"], exectype=bt.Order.Limit,
                             price=pb["tp_price"])
            self._pending_bracket = None

        # --- Armed state machine (Pine lines 89-116) ---
        armed_long, armed_short = self.armed_sm.update(
            idx, switch_bull, switch_bear, self.p.max_wait
        )

        # --- SL points ---
        if self.p.sl_mode == "ATR":
            sl_points = atr_val * self.p.sl_atr_mult
        else:
            sl_points = self.p.sl_fixed / self.p.point_value

        # --- Entry conditions (Pine lines 142-161) ---
        is_flat = self.position.size == 0

        enter_long, enter_short = check_entry_conditions(
            armed_long=armed_long,
            armed_short=armed_short,
            has_red_pb=has_red_pb,
            has_green_pb=has_green_pb,
            in_session=in_session,
            is_flat=is_flat,
            close=close_val,
            vwap=vwap_val,
            use_vwap=self.p.use_vwap,
            regime=regime_val,
            use_regime=self.p.use_regime,
        )

        # --- Volume filter gate ---
        if not vol_ok:
            enter_long = False
            enter_short = False

        # --- Execute entries: market order only, defer SL/TP to next bar ---
        if enter_long:
            stop_price = close_val - sl_points
            tp_price = close_val + sl_points * self.p.rr_ratio

            self.buy(size=self.p.qty)
            self._pending_bracket = {
                "direction": "long", "sl_price": stop_price,
                "tp_price": tp_price, "qty": self.p.qty,
            }

            self.armed_sm.state.armed_long = False
            self.entry_price = close_val
            self.entry_direction = "long"
            self.trade_sl = stop_price
            self.trade_tp = tp_price
            self.trade_risk = sl_points
            self.reached_1r = False

        elif enter_short:
            stop_price = close_val + sl_points
            tp_price = close_val - sl_points * self.p.rr_ratio

            self.sell(size=self.p.qty)
            self._pending_bracket = {
                "direction": "short", "sl_price": stop_price,
                "tp_price": tp_price, "qty": self.p.qty,
            }

            self.armed_sm.state.armed_short = False
            self.entry_price = close_val
            self.entry_direction = "short"
            self.trade_sl = stop_price
            self.trade_tp = tp_price
            self.trade_risk = sl_points
            self.reached_1r = False

        # --- Session flatten AFTER entries (Pine lines 167-170) ---
        if should_flatten(in_session, self.position.size, self.p.use_sess):
            self._cancel_all_exit_orders()
            self.close()
            self.armed_sm.reset()
            self._reset_trade_state()
            return

        # --- Trailing stop management (Pine lines 176-220) ---
        # Skip trailing logic if bracket hasn't been submitted yet
        if self._pending_bracket is not None:
            return

        if self.position.size > 0 and self.entry_price is not None:
            entry = self.position.price
            tp = entry + self.trade_risk * self.p.rr_ratio

            if high_val >= entry + self.trade_risk:
                self.reached_1r = True

            if self.p.use_trail and self.reached_1r:
                trail_val = close_val - atr_val * self.p.sl_atr_mult
                new_sl = max(self.trade_sl, max(entry, trail_val))

                if new_sl != self.trade_sl:
                    self.trade_sl = new_sl
                    self._cancel_all_exit_orders()
                    self.sell(size=self.position.size,
                              exectype=bt.Order.Stop, price=self.trade_sl)
                    self.sell(size=self.position.size,
                              exectype=bt.Order.Limit, price=tp)

        elif self.position.size < 0 and self.entry_price is not None:
            entry = self.position.price
            tp = entry - self.trade_risk * self.p.rr_ratio

            if low_val <= entry - self.trade_risk:
                self.reached_1r = True

            if self.p.use_trail and self.reached_1r:
                trail_val = close_val + atr_val * self.p.sl_atr_mult
                new_sl = min(self.trade_sl, min(entry, trail_val))

                if new_sl != self.trade_sl:
                    self.trade_sl = new_sl
                    self._cancel_all_exit_orders()
                    self.buy(size=abs(self.position.size),
                             exectype=bt.Order.Stop, price=self.trade_sl)
                    self.buy(size=abs(self.position.size),
                             exectype=bt.Order.Limit, price=tp)

    def notify_trade(self, trade):
        """Reset trade state and cancel phantom exit orders when a trade closes.

        FIX for CRITICAL-6 (phantom orders): When a trade closes via one
        leg of the bracket (e.g. SL fills), the other leg (TP) remains
        open as a phantom order. If not cancelled it eventually fills at
        an unrelated future price, creating an unintended position that
        the strategy never manages. This caused the strategy to stop
        producing new trades after ~47 fills.
        """
        if trade.isclosed:
            self._cancel_all_exit_orders()
            self._reset_trade_state()

    def _reset_trade_state(self):
        """Clear trade tracking variables."""
        self.trade_sl = None
        self.trade_tp = None
        self.trade_risk = None
        self.reached_1r = False
        self.entry_price = None
        self.entry_direction = None
        self._pending_bracket = None

    def _cancel_all_exit_orders(self):
        """
        Cancel ALL pending exit orders (both stop and limit).
        FIX for CRITICAL-1: The old _find_exit_order() only returned the first
        matching order, leaving phantom orders from bracket creation.
        """
        for order in list(self.broker.get_orders_open()):
            if order.data == self.data_1h and order.exectype in (
                bt.Order.Stop, bt.Order.Limit, bt.Order.StopLimit
            ):
                self.cancel(order)
