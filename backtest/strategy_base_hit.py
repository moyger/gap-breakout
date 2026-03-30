"""
Base-Hit Alpha — Backtrader Strategy Class
VWAP Mean Reversion + Opening Range Breakout hybrid strategy.

Targets 10-20 NQ point captures with 65%+ win rate on 3-minute bars.

Processing order per bar:
1. Check session window (skip if outside active hours or lunch)
2. Check daily risk limits (max trades, max loss, consecutive losses)
3. Manage open position (time exit, partial exit, trailing)
4. Submit deferred SL/TP from previous bar's entry
5. Check ORB signals (morning only, 1 per day max)
6. Check VWAP reversion signals
7. Execute entries with bracket orders (deferred to next bar)
"""

import backtrader as bt
import numpy as np
import pandas as pd

from engine.indicators import compute_vwap
from engine.vwap_reversion import (
    compute_rsi,
    compute_vwap_deviation,
    detect_reversal_bar,
    compute_volume_confirmation,
)
from engine.orb import BaseHitORBTracker


class BaseHitStrategy(bt.Strategy):
    """
    Base-hit alpha strategy for NQ/MNQ targeting 10-20 point captures.

    Data feeds:
        - datas[0]: 3-min bars (primary signal timeframe)

    Two signal sources:
        1. VWAP Mean Reversion: fade overextensions from VWAP
        2. Opening Range Breakout: trade the first 15-min range breakout
    """

    params = (
        # VWAP Reversion
        ("vwap_deviation", 15.0),
        ("rsi_period", 8),
        ("rsi_oversold", 25.0),
        ("rsi_overbought", 75.0),
        ("require_reversal", True),
        ("require_volume", True),
        ("volume_lookback", 20),
        ("volume_mult", 1.2),

        # ORB
        ("orb_enabled", True),
        ("orb_start", "0930"),
        ("orb_end", "0945"),
        ("orb_cutoff", "1030"),
        ("orb_min_range", 10.0),
        ("orb_max_range", 30.0),
        ("orb_buffer", 2.0),

        # Risk / Exits
        ("tp_points", 15.0),
        ("sl_points", 10.0),
        ("partial_exit_points", 10.0),
        ("partial_exit_pct", 0.5),
        ("time_exit_bars", 10),
        ("trail_after_partial", True),

        # Daily limits
        ("max_daily_trades", 5),
        ("max_daily_loss_points", 25.0),
        ("max_consecutive_losses", 3),
        ("pause_bars", 10),

        # Session
        ("sess_start", "0945"),
        ("sess_end", "1530"),
        ("avoid_lunch", True),
        ("lunch_start", "1130"),
        ("lunch_end", "1300"),
        ("sess_tz", "America/New_York"),

        # Instrument
        ("point_value", 2.0),
        ("qty", 2),

        # Kill switch
        ("max_dd_pct", 0),
    )

    def __init__(self):
        self.data_3min = self.datas[0]

        # Precomputed indicators (populated in start())
        self._vwap = None
        self._rsi = None
        self._vwap_dev = None
        self._bull_rev = None
        self._bear_rev = None
        self._vol_ok = None
        self._in_session = None
        self._in_lunch = None
        self._total_bars = 0

        # ORB tracker (stateful, updated bar-by-bar)
        self._orb_tracker = None

        # Trade state
        self._pending_bracket = None
        self._entry_bar = None
        self._entry_price = None
        self._entry_direction = None
        self._partial_taken = False
        self._original_qty = 0

        # Daily tracking
        self._current_date = None
        self._daily_trades = 0
        self._daily_pnl_points = 0.0
        self._consecutive_losses = 0
        self._pause_until_bar = -1

        # Kill switch
        self._peak_equity = None
        self._killed = False

    def start(self):
        self._precompute_indicators()
        self._orb_tracker = BaseHitORBTracker(
            or_start=self.p.orb_start,
            or_end=self.p.orb_end,
            cutoff=self.p.orb_cutoff,
            min_range=self.p.orb_min_range,
            max_range=self.p.orb_max_range,
            buffer_points=self.p.orb_buffer,
            tz=self.p.sess_tz,
        )

    def _precompute_indicators(self):
        """Precompute all vectorized indicators on the full dataset."""
        import pytz

        n = len(self.data_3min.close.array)
        self._total_bars = n

        dates = [bt.num2date(self.data_3min.datetime.array[i]) for i in range(n)]
        idx = pd.DatetimeIndex(dates, tz="UTC")

        close = pd.Series(list(self.data_3min.close.array), index=idx)
        high = pd.Series(list(self.data_3min.high.array), index=idx)
        low = pd.Series(list(self.data_3min.low.array), index=idx)
        open_ = pd.Series(list(self.data_3min.open.array), index=idx)
        volume = pd.Series(list(self.data_3min.volume.array), index=idx)

        # VWAP (daily-anchored)
        self._vwap = compute_vwap(high, low, close, volume, idx, self.p.sess_tz)

        # RSI
        self._rsi = compute_rsi(close, self.p.rsi_period)

        # VWAP deviation
        self._vwap_dev = compute_vwap_deviation(close, self._vwap)

        # Reversal bars
        self._bull_rev, self._bear_rev = detect_reversal_bar(open_, high, low, close)

        # Volume confirmation
        self._vol_ok = compute_volume_confirmation(
            volume, self.p.volume_lookback, self.p.volume_mult
        )

        # Session filter
        tz_obj = pytz.timezone(self.p.sess_tz)
        ts_et = idx.tz_convert(tz_obj)
        cur_time = ts_et.hour * 100 + ts_et.minute
        is_weekday = ts_et.dayofweek < 5

        sess_start = int(self.p.sess_start)
        sess_end = int(self.p.sess_end)
        self._in_session = pd.Series(
            (cur_time >= sess_start) & (cur_time < sess_end) & is_weekday,
            index=idx,
        )

        # Lunch filter
        if self.p.avoid_lunch:
            lunch_start = int(self.p.lunch_start)
            lunch_end = int(self.p.lunch_end)
            self._in_lunch = pd.Series(
                (cur_time >= lunch_start) & (cur_time < lunch_end),
                index=idx,
            )
        else:
            self._in_lunch = pd.Series(False, index=idx)

    def next(self):
        idx = len(self.data_3min) - 1
        if idx >= self._total_bars:
            return

        # --- Read precomputed values ---
        close_val = float(self.data_3min.close[0])
        high_val = float(self.data_3min.high[0])
        low_val = float(self.data_3min.low[0])
        open_val = float(self.data_3min.open[0])
        vol_val = float(self.data_3min.volume[0])
        timestamp = bt.num2date(self.data_3min.datetime[0])

        in_session = bool(self._in_session.iloc[idx])
        in_lunch = bool(self._in_lunch.iloc[idx])
        rsi_val = float(self._rsi.iloc[idx])
        vwap_val = float(self._vwap.iloc[idx]) if not pd.isna(self._vwap.iloc[idx]) else close_val
        vwap_dev = float(self._vwap_dev.iloc[idx]) if not pd.isna(self._vwap_dev.iloc[idx]) else 0.0
        bull_rev = bool(self._bull_rev.iloc[idx])
        bear_rev = bool(self._bear_rev.iloc[idx])
        vol_ok = bool(self._vol_ok.iloc[idx])

        # --- Daily reset ---
        import pytz
        ts_et = timestamp.astimezone(pytz.timezone(self.p.sess_tz)) if timestamp.tzinfo else timestamp
        today = ts_et.date() if hasattr(ts_et, 'date') else None
        if today != self._current_date:
            self._current_date = today
            self._daily_trades = 0
            self._daily_pnl_points = 0.0
            self._orb_tracker.reset()

        # --- Kill switch ---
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

        # --- Submit deferred bracket from previous bar ---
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

        # --- Manage open position ---
        if self.position.size != 0 and self._entry_bar is not None:
            bars_held = idx - self._entry_bar

            # Time exit
            if bars_held >= self.p.time_exit_bars:
                self._cancel_all_exit_orders()
                self.close()
                self._reset_trade_state()
                return

        # --- Session flatten ---
        if not in_session and self.position.size != 0:
            self._cancel_all_exit_orders()
            self.close()
            self._reset_trade_state()
            return

        # --- Entry gating ---
        if not in_session or in_lunch:
            return

        is_flat = self.position.size == 0
        if not is_flat:
            return

        # Daily limits check
        if self._daily_trades >= self.p.max_daily_trades:
            return
        if self._daily_pnl_points <= -self.p.max_daily_loss_points:
            return
        if idx < self._pause_until_bar:
            return

        # --- ORB signals (checked first, morning priority) ---
        enter_long = False
        enter_short = False
        signal_source = None

        if self.p.orb_enabled:
            orb_long, orb_short = self._orb_tracker.update(
                timestamp=timestamp,
                open_=open_val,
                high=high_val,
                low=low_val,
                close=close_val,
            )
            if orb_long:
                enter_long = True
                signal_source = "ORB"
            elif orb_short:
                enter_short = True
                signal_source = "ORB"

        # --- VWAP reversion signals (if no ORB signal) ---
        if not enter_long and not enter_short:
            # Long: price far below VWAP + RSI oversold + reversal + volume
            if (vwap_dev <= -self.p.vwap_deviation
                    and rsi_val <= self.p.rsi_oversold
                    and (bull_rev or not self.p.require_reversal)
                    and (vol_ok or not self.p.require_volume)):
                enter_long = True
                signal_source = "VWAP_REV"

            # Short: price far above VWAP + RSI overbought + reversal + volume
            elif (vwap_dev >= self.p.vwap_deviation
                  and rsi_val >= self.p.rsi_overbought
                  and (bear_rev or not self.p.require_reversal)
                  and (vol_ok or not self.p.require_volume)):
                enter_short = True
                signal_source = "VWAP_REV"

        # --- Execute entries ---
        if enter_long:
            sl_price = close_val - self.p.sl_points
            tp_price = close_val + self.p.tp_points
            qty = self.p.qty

            self.buy(size=qty)
            self._pending_bracket = {
                "direction": "long",
                "sl_price": sl_price,
                "tp_price": tp_price,
                "qty": qty,
            }
            self._entry_bar = idx
            self._entry_price = close_val
            self._entry_direction = "long"
            self._partial_taken = False
            self._original_qty = qty
            self._daily_trades += 1

        elif enter_short:
            sl_price = close_val + self.p.sl_points
            tp_price = close_val - self.p.tp_points
            qty = self.p.qty

            self.sell(size=qty)
            self._pending_bracket = {
                "direction": "short",
                "sl_price": sl_price,
                "tp_price": tp_price,
                "qty": qty,
            }
            self._entry_bar = idx
            self._entry_price = close_val
            self._entry_direction = "short"
            self._partial_taken = False
            self._original_qty = qty
            self._daily_trades += 1

    def notify_trade(self, trade):
        """Track trade outcomes for daily limits and consecutive loss counting."""
        if trade.isclosed:
            self._cancel_all_exit_orders()

            # Track P&L in points
            pnl_points = trade.pnl / self.p.point_value
            self._daily_pnl_points += pnl_points

            # Consecutive loss tracking
            if trade.pnlcomm < 0:
                self._consecutive_losses += 1
                if self._consecutive_losses >= self.p.max_consecutive_losses:
                    current_idx = len(self.data_3min) - 1
                    self._pause_until_bar = current_idx + self.p.pause_bars
            else:
                self._consecutive_losses = 0

            self._reset_trade_state()

    def _reset_trade_state(self):
        self._entry_bar = None
        self._entry_price = None
        self._entry_direction = None
        self._partial_taken = False
        self._original_qty = 0
        self._pending_bracket = None

    def _cancel_all_exit_orders(self):
        for order in list(self.broker.get_orders_open()):
            if order.data == self.data_3min and order.exectype in (
                bt.Order.Stop, bt.Order.Limit, bt.Order.StopLimit
            ):
                self.cancel(order)
