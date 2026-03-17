"""
Gap Breakout ORB — Backtrader Strategy Class

Dave Mabe philosophy:
1. Filter: Gap >= 3.5%, RVOL >= 2.0, Price > $5
2. Entry: Price crosses above high of first 15-min candle (ORB)
3. Stop: 1x ATR(14) below entry
4. Exit: 16:00 ET (market close) OR 120 minutes after entry
5. Max 1 trade per day per ticker

Uses the ORB engine for range detection and adds:
- ATR-based stop loss (instead of range-based)
- Time-stop exit (120 min max duration)
- Gap/RVOL pre-filtering (done at data-load level)
"""

import backtrader as bt
import pandas as pd
import pytz

from engine.orb import ORBEngine
from engine.indicators import compute_atr


class GapBreakoutStrategy(bt.Strategy):
    """
    Backtrader implementation of the Mabe Gap Breakout strategy.

    Data feeds:
        - datas[0]: intraday bars (5-min or 1-min)

    Gap/RVOL filtering is done upstream (at data selection level).
    This strategy handles ORB entry + ATR stop + time exit.
    """

    params = (
        # ORB range
        ("range_minutes", 15),
        ("open_hour", 9),
        ("open_minute", 30),
        # Session
        ("last_entry_hour", 12),
        ("last_entry_minute", 0),
        ("flatten_hour", 16),
        ("flatten_minute", 0),
        # Risk — ATR stop
        ("atr_period", 14),
        ("sl_atr_mult", 1.0),      # 1x ATR stop per Mabe
        ("rr_ratio", 2.0),
        ("time_exit_mins", 120),    # Hard time stop
        ("qty", 100),
        # Instrument
        ("point_value", 1.0),       # Equities = $1/share
        # Timezone
        ("tz_str", "America/New_York"),
        # Gap filter (for logging/validation, filtering is done upstream)
        ("gap_pct", 0.0),
        ("rvol", 0.0),
        ("ticker", ""),
    )

    def __init__(self):
        self.data_main = self.datas[0]

        self.orb = ORBEngine(
            range_minutes=self.p.range_minutes,
            open_hour=self.p.open_hour,
            open_minute=self.p.open_minute,
            last_entry_hour=self.p.last_entry_hour,
            last_entry_minute=self.p.last_entry_minute,
            flatten_hour=self.p.flatten_hour,
            flatten_minute=self.p.flatten_minute,
            stop_mode="opposite",   # Range-based detection, but we override SL with ATR
            rr_ratio=self.p.rr_ratio,
            tz_str=self.p.tz_str,
        )

        self.tz = pytz.timezone(self.p.tz_str)
        self.entry_price = None
        self.entry_time = None
        self.entry_direction = None
        self.atr_at_entry = None
        self._precomputed_atr = None

    def start(self):
        """Precompute ATR from full dataset to avoid lookahead bias."""
        df = pd.DataFrame({
            "high": self.data_main.high.array,
            "low": self.data_main.low.array,
            "close": self.data_main.close.array,
        })
        self._precomputed_atr = compute_atr(
            df["high"], df["low"], df["close"],
            period=self.p.atr_period,
        )

    def next(self):
        idx = len(self.data_main) - 1
        if idx < self.p.atr_period + 1:
            return

        ts = bt.num2date(self.data_main.datetime[0])
        if ts.tzinfo is None:
            ts = pd.Timestamp(ts, tz="UTC")
        else:
            ts = pd.Timestamp(ts)
        ts_et = ts.astimezone(self.tz)

        high_val = float(self.data_main.high[0])
        low_val = float(self.data_main.low[0])
        close_val = float(self.data_main.close[0])

        # --- Time stop: exit after N minutes ---
        if self.position.size != 0 and self.entry_time is not None:
            elapsed = (ts_et - self.entry_time).total_seconds() / 60.0
            if elapsed >= self.p.time_exit_mins:
                self._cancel_all_orders()
                self.close()
                self._reset()
                return

        # --- ORB signal ---
        signal = self.orb.update(ts, high_val, low_val, close_val)
        action = signal["action"]

        # --- Flatten at session end ---
        if action == "FLATTEN" and self.position.size != 0:
            self._cancel_all_orders()
            self.close()
            self._reset()
            return

        # --- Entry ---
        if action in ("ENTER_LONG", "ENTER_SHORT") and self.position.size == 0:
            atr = self._precomputed_atr.iloc[idx]
            if pd.isna(atr) or atr <= 0:
                return

            sl_distance = atr * self.p.sl_atr_mult

            if action == "ENTER_LONG":
                stop_price = close_val - sl_distance
                target_price = close_val + sl_distance * self.p.rr_ratio

                self.buy(size=self.p.qty)
                self.sell(size=self.p.qty, exectype=bt.Order.Stop,
                          price=stop_price)
                self.sell(size=self.p.qty, exectype=bt.Order.Limit,
                          price=target_price)

                self.entry_price = close_val
                self.entry_time = ts_et
                self.entry_direction = "long"
                self.atr_at_entry = atr

            elif action == "ENTER_SHORT":
                stop_price = close_val + sl_distance
                target_price = close_val - sl_distance * self.p.rr_ratio

                self.sell(size=self.p.qty)
                self.buy(size=self.p.qty, exectype=bt.Order.Stop,
                         price=stop_price)
                self.buy(size=self.p.qty, exectype=bt.Order.Limit,
                         price=target_price)

                self.entry_price = close_val
                self.entry_time = ts_et
                self.entry_direction = "short"
                self.atr_at_entry = atr

    def notify_trade(self, trade):
        if trade.isclosed:
            self._cancel_all_orders()
            self._reset()

    def _reset(self):
        self.entry_price = None
        self.entry_time = None
        self.entry_direction = None
        self.atr_at_entry = None

    def _cancel_all_orders(self):
        for order in list(self.broker.get_orders_open()):
            if order.data == self.data_main and order.exectype in (
                bt.Order.Stop, bt.Order.Limit, bt.Order.StopLimit
            ):
                self.cancel(order)
