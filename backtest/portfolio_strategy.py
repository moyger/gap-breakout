"""
Portfolio Gap Breakout — Multi-Data Backtrader Strategy

Manages N data feeds simultaneously. Each feed is a different stock ticker.
On each bar:
  1. Check gap calendar — only trade tickers that qualify today
  2. Rank and select top N candidates
  3. Enter ORB breakout with ATR stop + time exit
  4. Manage capital across concurrent positions

Key design:
  - One ORBEngine per data feed (independent daily state)
  - Precomputed ATR per feed (no lookahead bias)
  - Gap calendar injected as strategy parameter
  - Shared broker enforces capital allocation limits
"""

from __future__ import annotations

import logging
from datetime import date

import backtrader as bt
import pandas as pd
import pytz

from engine.orb import ORBEngine
from engine.indicators import compute_atr

logger = logging.getLogger(__name__)


class PortfolioGapBreakoutStrategy(bt.Strategy):
    """
    Multi-data Backtrader strategy for portfolio-level gap breakout trading.

    Data feeds:
        - datas[0..N]: one intraday feed per ticker, named with ticker symbol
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
        ("sl_atr_mult", 1.0),
        ("rr_ratio", 2.0),
        ("time_exit_mins", 120),
        # Portfolio
        ("max_positions", 5),
        ("alloc_mode", "equal_weight"),   # "equal_weight" or "atr_parity"
        ("max_alloc_pct", 0.20),          # Max 20% of capital per position
        # Gap calendar: dict[date, list[dict]] injected by runner
        ("gap_calendar", None),
        # Instrument
        ("point_value", 1.0),
        ("tz_str", "America/New_York"),
    )

    def __init__(self):
        self.tz = pytz.timezone(self.p.tz_str)

        # Per-feed state
        self.orb_engines = {}
        self.feed_state = {}
        self._precomputed_atr = {}

        for data in self.datas:
            self.orb_engines[data] = ORBEngine(
                range_minutes=self.p.range_minutes,
                open_hour=self.p.open_hour,
                open_minute=self.p.open_minute,
                last_entry_hour=self.p.last_entry_hour,
                last_entry_minute=self.p.last_entry_minute,
                flatten_hour=self.p.flatten_hour,
                flatten_minute=self.p.flatten_minute,
                stop_mode="opposite",
                rr_ratio=self.p.rr_ratio,
                tz_str=self.p.tz_str,
                min_range_size=0.0,  # Equities: no minimum
            )
            self.feed_state[data] = {
                "entry_price": None,
                "entry_time": None,
                "entry_direction": None,
                "atr_at_entry": None,
            }

    def start(self):
        """Precompute ATR for each data feed."""
        for data in self.datas:
            try:
                df = pd.DataFrame({
                    "high": data.high.array,
                    "low": data.low.array,
                    "close": data.close.array,
                })
                self._precomputed_atr[data] = compute_atr(
                    df["high"], df["low"], df["close"],
                    period=self.p.atr_period,
                )
            except Exception as e:
                logger.warning(f"ATR precompute failed for {data._name}: {e}")
                self._precomputed_atr[data] = pd.Series(dtype=float)

    def next(self):
        # Get current date from master clock (datas[0])
        dt = self.datetime.date()

        # Look up today's gap candidates
        gap_calendar = self.p.gap_calendar or {}
        gap_today = gap_calendar.get(dt, [])
        qualifying_tickers = {c["ticker"] for c in gap_today}

        for data in self.datas:
            ticker = data._name
            idx = len(data) - 1

            # Skip if not enough data for ATR
            if idx < self.p.atr_period + 1:
                continue

            # Skip if data has NaN (feed not active yet)
            close_val = data.close[0]
            if close_val != close_val:  # NaN check
                continue

            ts = bt.num2date(data.datetime[0])
            if ts.tzinfo is None:
                ts = pd.Timestamp(ts, tz="UTC")
            else:
                ts = pd.Timestamp(ts)
            ts_et = ts.astimezone(self.tz)

            high_val = float(data.high[0])
            low_val = float(data.low[0])
            close_val = float(close_val)

            pos = self.getposition(data)
            state = self.feed_state[data]

            # --- TIME STOP: exit after N minutes ---
            if pos.size != 0 and state["entry_time"] is not None:
                elapsed = (ts_et - state["entry_time"]).total_seconds() / 60.0
                if elapsed >= self.p.time_exit_mins:
                    self._close_position(data)
                    continue

            # --- ORB signal ---
            signal = self.orb_engines[data].update(ts, high_val, low_val, close_val)
            action = signal["action"]

            # --- FLATTEN at session end ---
            if action == "FLATTEN" and pos.size != 0:
                self._close_position(data)
                continue

            # --- ENTRY ---
            if action in ("ENTER_LONG", "ENTER_SHORT") and pos.size == 0:
                # Gate 1: gap calendar check
                if ticker not in qualifying_tickers:
                    continue

                # Gate 2: max positions check
                if self._open_position_count() >= self.p.max_positions:
                    continue

                # Get ATR
                atr_series = self._precomputed_atr.get(data)
                if atr_series is None or idx >= len(atr_series):
                    continue
                atr = atr_series.iloc[idx]
                if pd.isna(atr) or atr <= 0:
                    continue

                # Position sizing
                qty = self._compute_position_size(data, atr)
                if qty <= 0:
                    continue

                sl_distance = atr * self.p.sl_atr_mult

                if action == "ENTER_LONG":
                    stop_price = close_val - sl_distance
                    target_price = close_val + sl_distance * self.p.rr_ratio

                    self.buy(data=data, size=qty)
                    self.sell(data=data, size=qty, exectype=bt.Order.Stop,
                              price=stop_price)
                    self.sell(data=data, size=qty, exectype=bt.Order.Limit,
                              price=target_price)

                    state["entry_price"] = close_val
                    state["entry_time"] = ts_et
                    state["entry_direction"] = "long"
                    state["atr_at_entry"] = atr

                    logger.info(
                        f"LONG {ticker} @ ${close_val:.2f} | "
                        f"SL=${stop_price:.2f} TP=${target_price:.2f} | "
                        f"qty={qty} | gap_day={dt}"
                    )

                elif action == "ENTER_SHORT":
                    stop_price = close_val + sl_distance
                    target_price = close_val - sl_distance * self.p.rr_ratio

                    self.sell(data=data, size=qty)
                    self.buy(data=data, size=qty, exectype=bt.Order.Stop,
                             price=stop_price)
                    self.buy(data=data, size=qty, exectype=bt.Order.Limit,
                             price=target_price)

                    state["entry_price"] = close_val
                    state["entry_time"] = ts_et
                    state["entry_direction"] = "short"
                    state["atr_at_entry"] = atr

                    logger.info(
                        f"SHORT {ticker} @ ${close_val:.2f} | "
                        f"SL=${stop_price:.2f} TP=${target_price:.2f} | "
                        f"qty={qty} | gap_day={dt}"
                    )

    def notify_trade(self, trade):
        if trade.isclosed:
            data = trade.data
            ticker = data._name
            pnl = trade.pnl
            logger.info(f"CLOSED {ticker} | P&L=${pnl:.2f}")
            self._cancel_orders_for(data)
            self._reset_state(data)

    def _open_position_count(self) -> int:
        """Count how many data feeds currently have open positions."""
        count = 0
        for data in self.datas:
            if self.getposition(data).size != 0:
                count += 1
        return count

    def _compute_position_size(self, data, atr: float) -> int:
        """Compute number of shares based on allocation mode."""
        price = data.close[0]
        if price <= 0:
            return 0

        capital = self.broker.getvalue()

        if self.p.alloc_mode == "equal_weight":
            alloc = capital * self.p.max_alloc_pct
            return int(alloc / price)

        elif self.p.alloc_mode == "atr_parity":
            # Equal dollar risk per position: risk 1% of capital at the stop
            risk_per_share = atr * self.p.sl_atr_mult
            if risk_per_share <= 0:
                return 0
            risk_budget = capital * 0.01
            qty = int(risk_budget / risk_per_share)
            # Cap at max_alloc_pct of capital
            max_qty = int((capital * self.p.max_alloc_pct) / price)
            return min(qty, max_qty)

        return 0

    def _close_position(self, data):
        """Close position and cancel all pending orders for a data feed."""
        self._cancel_orders_for(data)
        self.close(data=data)
        self._reset_state(data)

    def _reset_state(self, data):
        """Reset per-feed tracking state."""
        state = self.feed_state.get(data)
        if state:
            state["entry_price"] = None
            state["entry_time"] = None
            state["entry_direction"] = None
            state["atr_at_entry"] = None

    def _cancel_orders_for(self, data):
        """Cancel all pending stop/limit orders for a specific data feed."""
        for order in list(self.broker.get_orders_open()):
            if order.data == data and order.exectype in (
                bt.Order.Stop, bt.Order.Limit, bt.Order.StopLimit
            ):
                self.cancel(order)
