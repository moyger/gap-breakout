"""
EMA Crossover Strategy — Backtrader Strategy Class
A simple 9/21 EMA crossover strategy for comparison against Trend Catcher.

Entry: Buy when fast EMA crosses above slow EMA, Short when it crosses below.
Exit: SL/TP bracket (ATR-based) or opposite crossover (reversal).
Session flatten at end of US session if session filter is enabled.

This is a SEPARATE strategy — it does NOT modify any engine/ modules or
the TrendCatcherStrategy class (Pine Script parity constraint).
"""

import backtrader as bt
import numpy as np
import pandas as pd

from engine.indicators import compute_ema, compute_atr
from engine.session import check_session, should_flatten


class EMACrossoverStrategy(bt.Strategy):
    """
    9/21 EMA Crossover strategy for ETHUSDT perpetuals.

    Data feeds:
        - datas[0]: 1H bars (primary — used for signals)
        - datas[1]: 5-min bars (loaded by feeds but not used for signals)
    """

    params = (
        # EMA crossover
        ("ema_fast", 9),
        ("ema_slow", 21),
        # ATR for SL calculation
        ("atr_length", 14),
        ("sl_atr_mult", 2.0),
        ("rr_ratio", 2.0),
        # Session filter
        ("use_sess", True),
        ("sess_start", "0930"),
        ("sess_end", "1300"),
        ("sess_tz", "America/New_York"),
        # Position sizing
        ("qty", 1.0),
        ("point_value", 1.0),
        # Kill switch
        ("max_dd_pct", 0),
    )

    def __init__(self):
        self.data_1h = self.datas[0]

        # Trade tracking
        self.trade_sl = None
        self.trade_tp = None
        self.trade_risk = None
        self.entry_price = None
        self.entry_direction = None

        # Deferred SL/TP bracket: submitted on the NEXT bar after entry.
        # Without deferral, Backtrader COC mode processes SL/TP against
        # the entry bar's OHLC, causing instant SL fills.
        self._pending_bracket = None

        # Multi-timeframe deduplication guard
        self._last_1h_idx = -1

        # Precomputed indicator storage
        self._ema_fast = None
        self._ema_slow = None
        self._atr = None
        self._cross_above = None
        self._cross_below = None
        self._in_session = None
        self._total_bars = 0

        # Kill switch state
        self._peak_equity = None
        self._killed = False

    def start(self):
        """Precompute ALL indicators on the FULL dataset."""
        self._precompute_indicators()

    def _extract_series(self, data_feed, field):
        arr = getattr(data_feed, field).array
        return list(arr)

    def _precompute_indicators(self):
        n = len(self.data_1h.close.array)
        self._total_bars = n

        dates_1h = [bt.num2date(self.data_1h.datetime.array[i])
                     for i in range(n)]
        idx_1h = pd.DatetimeIndex(dates_1h, tz="UTC")

        close_1h = pd.Series(list(self.data_1h.close.array), index=idx_1h)
        high_1h = pd.Series(list(self.data_1h.high.array), index=idx_1h)
        low_1h = pd.Series(list(self.data_1h.low.array), index=idx_1h)

        # EMAs
        self._ema_fast = compute_ema(close_1h, self.p.ema_fast)
        self._ema_slow = compute_ema(close_1h, self.p.ema_slow)

        # ATR for SL calculation
        self._atr = compute_atr(high_1h, low_1h, close_1h, self.p.atr_length)

        # Crossover detection
        fast = self._ema_fast
        slow = self._ema_slow
        prev_fast = fast.shift(1)
        prev_slow = slow.shift(1)

        self._cross_above = (fast > slow) & (prev_fast <= prev_slow)
        self._cross_below = (fast < slow) & (prev_fast >= prev_slow)

        # Fill NaN from shift
        self._cross_above = self._cross_above.fillna(False)
        self._cross_below = self._cross_below.fillna(False)

        # Session filter
        self._in_session = pd.Series(
            [check_session(ts, self.p.sess_start, self.p.sess_end, self.p.sess_tz)
             for ts in idx_1h],
            index=idx_1h,
        )

    def next(self):
        idx = len(self.data_1h) - 1
        if idx >= self._total_bars:
            return

        # Multi-timeframe dedup: only act on NEW 1H bars
        if idx == self._last_1h_idx:
            return
        self._last_1h_idx = idx

        # Kill switch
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
                if self.position.size != 0:
                    self.close()
                    self._pending_bracket = None
                return

        # Read precomputed values
        cross_above = bool(self._cross_above.iloc[idx])
        cross_below = bool(self._cross_below.iloc[idx])
        in_session = bool(self._in_session.iloc[idx])
        atr_val = float(self._atr.iloc[idx])
        close_val = float(self.data_1h.close[0])

        # Submit deferred SL/TP from previous bar's entry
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

        # SL points (ATR-based)
        sl_points = atr_val * self.p.sl_atr_mult

        # Session gate
        session_ok = not self.p.use_sess or in_session
        is_flat = self.position.size == 0
        is_long = self.position.size > 0
        is_short = self.position.size < 0

        # Entry / Reversal logic
        if cross_above and session_ok:
            if is_short:
                # Reversal: close short, then go long
                self._cancel_all_exit_orders()
                self.close()
                self._reset_trade_state()

            if is_flat or is_short:
                stop_price = close_val - sl_points
                tp_price = close_val + sl_points * self.p.rr_ratio

                self.buy(size=self.p.qty)
                self._pending_bracket = {
                    "direction": "long", "sl_price": stop_price,
                    "tp_price": tp_price, "qty": self.p.qty,
                }
                self.entry_price = close_val
                self.entry_direction = "long"
                self.trade_sl = stop_price
                self.trade_tp = tp_price
                self.trade_risk = sl_points

        elif cross_below and session_ok:
            if is_long:
                # Reversal: close long, then go short
                self._cancel_all_exit_orders()
                self.close()
                self._reset_trade_state()

            if is_flat or is_long:
                stop_price = close_val + sl_points
                tp_price = close_val - sl_points * self.p.rr_ratio

                self.sell(size=self.p.qty)
                self._pending_bracket = {
                    "direction": "short", "sl_price": stop_price,
                    "tp_price": tp_price, "qty": self.p.qty,
                }
                self.entry_price = close_val
                self.entry_direction = "short"
                self.trade_sl = stop_price
                self.trade_tp = tp_price
                self.trade_risk = sl_points

        # Session flatten AFTER entries
        if should_flatten(in_session, self.position.size, self.p.use_sess):
            self._cancel_all_exit_orders()
            self.close()
            self._reset_trade_state()
            return

    def notify_trade(self, trade):
        """Cancel phantom exit orders when a trade closes."""
        if trade.isclosed:
            self._cancel_all_exit_orders()
            self._reset_trade_state()

    def _reset_trade_state(self):
        self.trade_sl = None
        self.trade_tp = None
        self.trade_risk = None
        self.entry_price = None
        self.entry_direction = None
        self._pending_bracket = None

    def _cancel_all_exit_orders(self):
        for order in list(self.broker.get_orders_open()):
            if order.data == self.data_1h and order.exectype in (
                bt.Order.Stop, bt.Order.Limit, bt.Order.StopLimit
            ):
                self.cancel(order)
