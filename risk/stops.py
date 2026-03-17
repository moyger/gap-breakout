"""
SL/TP calculation and trailing stop management for MNQ futures.

Mirrors the bracket and trailing logic from trend-catcher-strategy.pine
(lines 144-220). All price arithmetic uses index points (not dollars);
callers convert to dollars via point_value when needed.

Pine Script reference
---------------------
sl_points = atr * sl_atr_mult            (ATR mode)
sl_points = sl_fixed / syminfo.pointvalue (Fixed $ mode)

Bracket (long):
    stop  = entry - sl_points
    limit = entry + sl_points * rr_ratio

Bracket (short):
    stop  = entry + sl_points
    limit = entry - sl_points * rr_ratio

Trailing after 1R (long):
    if high >= entry + trade_risk -> reached_1r = True
    trail_val = close - atr * sl_atr_mult
    trade_sl  = max(trade_sl, max(entry, trail_val))

Trailing after 1R (short):
    if low <= entry - trade_risk -> reached_1r = True
    trail_val = close + atr * sl_atr_mult
    trade_sl  = min(trade_sl, min(entry, trail_val))
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MNQ_POINT_VALUE: float = 2.0  # $2 per index point for Micro E-mini Nasdaq


class Direction(Enum):
    """Trade direction."""
    LONG = 1
    SHORT = -1


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------

def compute_sl_points(
    atr: float,
    sl_mode: str,
    sl_atr_mult: float = 2.5,
    sl_fixed: float = 200.0,
    point_value: float = MNQ_POINT_VALUE,
) -> float:
    """Return stop-loss distance in index points.

    Parameters
    ----------
    atr : float
        Current ATR value in index points.
    sl_mode : str
        ``"ATR"`` for adaptive or ``"Fixed"`` / ``"Fixed $"`` for fixed-dollar.
    sl_atr_mult : float
        Multiplier applied to ATR (used only when *sl_mode* is ``"ATR"``).
    sl_fixed : float
        Fixed dollar amount per contract (used only when *sl_mode* is fixed).
    point_value : float
        Dollar value of one index point.  MNQ = 2.0.

    Returns
    -------
    float
        Stop distance in index points (always positive).

    Raises
    ------
    ValueError
        If *sl_mode* is not recognised or inputs are non-positive.
    """
    if atr <= 0:
        raise ValueError(f"ATR must be positive, got {atr}")
    if point_value <= 0:
        raise ValueError(f"point_value must be positive, got {point_value}")

    mode = sl_mode.strip().upper()
    if mode == "ATR":
        if sl_atr_mult <= 0:
            raise ValueError(f"sl_atr_mult must be positive, got {sl_atr_mult}")
        return atr * sl_atr_mult
    elif mode in ("FIXED", "FIXED $"):
        if sl_fixed <= 0:
            raise ValueError(f"sl_fixed must be positive, got {sl_fixed}")
        return sl_fixed / point_value
    else:
        raise ValueError(
            f"Unknown sl_mode '{sl_mode}'. Use 'ATR' or 'Fixed'."
        )


@dataclass(frozen=True)
class Bracket:
    """Immutable bracket order levels."""
    stop_price: float
    take_profit_price: float


def compute_bracket(
    entry_price: float,
    sl_points: float,
    rr_ratio: float,
    direction: Direction | int,
) -> Bracket:
    """Return stop and take-profit prices for a bracket order.

    Parameters
    ----------
    entry_price : float
        Fill price of the entry order.
    sl_points : float
        Stop-loss distance in index points (positive).
    rr_ratio : float
        Reward-to-risk ratio.  TP distance = sl_points * rr_ratio.
    direction : Direction or int
        ``Direction.LONG`` / ``1`` or ``Direction.SHORT`` / ``-1``.

    Returns
    -------
    Bracket
        Named tuple with *stop_price* and *take_profit_price*.
    """
    if isinstance(direction, int):
        direction = Direction(direction)

    if sl_points <= 0:
        raise ValueError(f"sl_points must be positive, got {sl_points}")
    if rr_ratio <= 0:
        raise ValueError(f"rr_ratio must be positive, got {rr_ratio}")

    if direction is Direction.LONG:
        stop = entry_price - sl_points
        tp = entry_price + sl_points * rr_ratio
    else:
        stop = entry_price + sl_points
        tp = entry_price - sl_points * rr_ratio

    return Bracket(stop_price=stop, take_profit_price=tp)


# ---------------------------------------------------------------------------
# Trailing-stop state machine
# ---------------------------------------------------------------------------

class TrailingStopManager:
    """Manages the trail-after-1R logic for one trade at a time.

    Lifecycle
    ---------
    1. Call :meth:`on_entry` when a new position is opened.
    2. Call :meth:`update` on every subsequent bar with current OHLC + ATR.
    3. Read :attr:`stop_price` and :attr:`take_profit` to place/amend orders.
    4. Call :meth:`reset` when the position is closed (or rely on the next
       :meth:`on_entry` which resets automatically).

    The manager is direction-aware: for longs the stop only ratchets *up*;
    for shorts it only ratchets *down* -- exactly matching the Pine Script
    ``math.max`` / ``math.min`` guards.
    """

    def __init__(self) -> None:
        self._direction: Optional[Direction] = None
        self._entry_price: float = 0.0
        self._sl_points: float = 0.0
        self._rr_ratio: float = 0.0
        self._stop_price: float = 0.0
        self._take_profit: float = 0.0
        self._reached_1r: bool = False
        self._trail_enabled: bool = False
        self._active: bool = False

    # -- read-only properties ------------------------------------------------

    @property
    def active(self) -> bool:
        """True while a trade is being tracked."""
        return self._active

    @property
    def direction(self) -> Optional[Direction]:
        return self._direction

    @property
    def entry_price(self) -> float:
        return self._entry_price

    @property
    def stop_price(self) -> float:
        """Current stop-loss price (may have trailed from initial)."""
        return self._stop_price

    @property
    def take_profit(self) -> float:
        """Take-profit price (fixed at entry, never changes)."""
        return self._take_profit

    @property
    def reached_1r(self) -> bool:
        """True once price has moved 1R in the trade's favour."""
        return self._reached_1r

    # -- lifecycle -----------------------------------------------------------

    def on_entry(
        self,
        entry_price: float,
        sl_points: float,
        rr_ratio: float,
        direction: Direction | int,
        trail_enabled: bool = False,
    ) -> Bracket:
        """Initialise tracking for a new trade and return the initial bracket.

        Parameters
        ----------
        entry_price : float
            Fill price.
        sl_points : float
            Stop distance in index points.
        rr_ratio : float
            Risk-reward ratio.
        direction : Direction or int
            LONG (1) or SHORT (-1).
        trail_enabled : bool
            Whether to engage the trail-after-1R logic.

        Returns
        -------
        Bracket
            Initial stop and take-profit levels.
        """
        if isinstance(direction, int):
            direction = Direction(direction)

        bracket = compute_bracket(entry_price, sl_points, rr_ratio, direction)

        self._direction = direction
        self._entry_price = entry_price
        self._sl_points = sl_points
        self._rr_ratio = rr_ratio
        self._stop_price = bracket.stop_price
        self._take_profit = bracket.take_profit_price
        self._reached_1r = False
        self._trail_enabled = trail_enabled
        self._active = True

        return bracket

    def update(
        self,
        high: float,
        low: float,
        close: float,
        atr: float,
        sl_atr_mult: float = 2.5,
    ) -> bool:
        """Process one bar and potentially tighten the stop.

        Parameters
        ----------
        high : float
            Bar high price.
        low : float
            Bar low price.
        close : float
            Bar close price.
        atr : float
            Current ATR value (for trailing calculation).
        sl_atr_mult : float
            ATR multiplier used in the trailing offset.

        Returns
        -------
        bool
            True if the stop price was moved on this bar.
        """
        if not self._active:
            return False

        old_stop = self._stop_price

        if self._direction is Direction.LONG:
            self._update_long(high, close, atr, sl_atr_mult)
        else:
            self._update_short(low, close, atr, sl_atr_mult)

        return self._stop_price != old_stop

    def reset(self) -> None:
        """Clear all state.  Call when the trade is closed."""
        self._direction = None
        self._entry_price = 0.0
        self._sl_points = 0.0
        self._rr_ratio = 0.0
        self._stop_price = 0.0
        self._take_profit = 0.0
        self._reached_1r = False
        self._trail_enabled = False
        self._active = False

    # -- internal helpers ----------------------------------------------------

    def _update_long(
        self,
        high: float,
        close: float,
        atr: float,
        sl_atr_mult: float,
    ) -> None:
        entry = self._entry_price
        trade_risk = self._sl_points

        # Check if 1R reached (high touches entry + risk)
        if high >= entry + trade_risk:
            self._reached_1r = True

        # Trail stop: move to breakeven at 1R, then trail with ATR
        if self._trail_enabled and self._reached_1r:
            trail_val = close - atr * sl_atr_mult
            # Never move SL down: take max of current stop, entry, and trail
            candidate = max(entry, trail_val)
            self._stop_price = max(self._stop_price, candidate)

    def _update_short(
        self,
        low: float,
        close: float,
        atr: float,
        sl_atr_mult: float,
    ) -> None:
        entry = self._entry_price
        trade_risk = self._sl_points

        # Check if 1R reached (low touches entry - risk)
        if low <= entry - trade_risk:
            self._reached_1r = True

        # Trail stop: move to breakeven at 1R, then trail with ATR
        if self._trail_enabled and self._reached_1r:
            trail_val = close + atr * sl_atr_mult
            # Never move SL up: take min of current stop, entry, and trail
            candidate = min(entry, trail_val)
            self._stop_price = min(self._stop_price, candidate)
