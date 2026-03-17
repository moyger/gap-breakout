"""
Opening Range Breakout (ORB) — Backtrader Strategy Class

Processes 1-minute bars. Identifies the opening range, enters on breakout,
manages stops/targets, and flattens at session end.
"""

import backtrader as bt
import pandas as pd

from engine.orb import ORBEngine


class ORBStrategy(bt.Strategy):
    """
    Backtrader implementation of the Opening Range Breakout strategy.

    Data feeds:
        - datas[0]: 1-min bars (primary and only feed)
    """

    params = (
        # Opening range
        ("range_minutes", 30),
        ("open_hour", 9),
        ("open_minute", 30),
        # Session
        ("last_entry_hour", 12),
        ("last_entry_minute", 0),
        ("flatten_hour", 15),
        ("flatten_minute", 55),
        # Risk
        ("stop_mode", "opposite"),  # "opposite" or "mid"
        ("rr_ratio", 2.0),
        ("qty", 1),
        # Instrument
        ("point_value", 2.0),
        # Timezone
        ("tz_str", "America/New_York"),
    )

    def __init__(self):
        self.data_1min = self.datas[0]

        self.orb = ORBEngine(
            range_minutes=self.p.range_minutes,
            open_hour=self.p.open_hour,
            open_minute=self.p.open_minute,
            last_entry_hour=self.p.last_entry_hour,
            last_entry_minute=self.p.last_entry_minute,
            flatten_hour=self.p.flatten_hour,
            flatten_minute=self.p.flatten_minute,
            stop_mode=self.p.stop_mode,
            rr_ratio=self.p.rr_ratio,
            tz_str=self.p.tz_str,
        )

        self.entry_price = None
        self.entry_direction = None

    def next(self):
        idx = len(self.data_1min) - 1
        if idx < 1:
            return

        ts = bt.num2date(self.data_1min.datetime[0])
        if ts.tzinfo is None:
            ts = pd.Timestamp(ts, tz="UTC")
        else:
            ts = pd.Timestamp(ts)

        high_val = float(self.data_1min.high[0])
        low_val = float(self.data_1min.low[0])
        close_val = float(self.data_1min.close[0])

        signal = self.orb.update(ts, high_val, low_val, close_val)
        action = signal["action"]

        # --- Flatten ---
        if action == "FLATTEN" and self.position.size != 0:
            self._cancel_all_orders()
            self.close()
            self._reset()
            return

        # --- Entry ---
        if action == "ENTER_LONG" and self.position.size == 0:
            self.buy(size=self.p.qty)
            # Submit stop and target
            self.sell(size=self.p.qty, exectype=bt.Order.Stop,
                      price=signal["stop_price"])
            self.sell(size=self.p.qty, exectype=bt.Order.Limit,
                      price=signal["target_price"])
            self.entry_price = close_val
            self.entry_direction = "long"

        elif action == "ENTER_SHORT" and self.position.size == 0:
            self.sell(size=self.p.qty)
            self.buy(size=self.p.qty, exectype=bt.Order.Stop,
                     price=signal["stop_price"])
            self.buy(size=self.p.qty, exectype=bt.Order.Limit,
                     price=signal["target_price"])
            self.entry_price = close_val
            self.entry_direction = "short"

    def notify_trade(self, trade):
        if trade.isclosed:
            self._cancel_all_orders()
            self._reset()

    def _reset(self):
        self.entry_price = None
        self.entry_direction = None

    def _cancel_all_orders(self):
        for order in list(self.broker.get_orders_open()):
            if order.data == self.data_1min and order.exectype in (
                bt.Order.Stop, bt.Order.Limit, bt.Order.StopLimit
            ):
                self.cancel(order)
