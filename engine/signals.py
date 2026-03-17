"""
Trend Catcher — Armed State Machine & Entry Signal Generation
Implements: arm/expire/cancel logic, entry conditions

Parity reference: trend-catcher-strategy.pine lines 89–161
"""

from dataclasses import dataclass, field


@dataclass
class ArmedState:
    """Tracks the armed state for pullback entries."""
    armed_long: bool = False
    armed_short: bool = False
    armed_bar: int = 0


class ArmedStateMachine:
    """
    The core entry logic. Trend switches do NOT trigger immediate entries.
    They arm the system, which then waits for a pullback.

    Processing order (must match Pine Script exactly):
    1. Arm on trend switch (cancel opposite)
    2. Expire if waited too long
    3. Cancel on opposite signal

    Pine Script (lines 89-116):
        On switch_bull:  arm long, cancel short, record bar
        On switch_bear:  arm short, cancel long, record bar
        Expire:          if bar_index - armed_bar > max_wait
        Cancel:          switch_bear cancels long, switch_bull cancels short
    """

    def __init__(self):
        self.state = ArmedState()

    def reset(self):
        """Clear all armed state (used on session flatten)."""
        self.state.armed_long = False
        self.state.armed_short = False
        self.state.armed_bar = 0

    def update(self, bar_index: int, switch_bull: bool, switch_bear: bool,
               max_wait: int) -> tuple[bool, bool]:
        """
        Process one bar through the armed state machine.

        Returns (armed_long, armed_short) after processing.
        """
        # Step 1: Arm on signal
        if switch_bull:
            self.state.armed_long = True
            self.state.armed_short = False
            self.state.armed_bar = bar_index

        if switch_bear:
            self.state.armed_short = True
            self.state.armed_long = False
            self.state.armed_bar = bar_index

        # Step 2: Expire if waited too long
        if self.state.armed_long and (bar_index - self.state.armed_bar > max_wait):
            self.state.armed_long = False

        if self.state.armed_short and (bar_index - self.state.armed_bar > max_wait):
            self.state.armed_short = False

        # Step 3: Cancel on opposite signal
        if switch_bear:
            self.state.armed_long = False

        if switch_bull:
            self.state.armed_short = False

        return self.state.armed_long, self.state.armed_short


def check_entry_conditions(
    armed_long: bool,
    armed_short: bool,
    has_red_pb: bool,
    has_green_pb: bool,
    in_session: bool,
    is_flat: bool,
    close: float,
    vwap: float,
    use_vwap: bool,
    regime: int = 0,
    use_regime: bool = False,
) -> tuple[bool, bool]:
    """
    Evaluate entry conditions for both directions.

    Pine Script (lines 148-151):
        enter_long  = armed_long  AND has_red_pb   AND in_session AND is_flat AND (close > vwap if use_vwap)
        enter_short = armed_short AND has_green_pb AND in_session AND is_flat AND (close < vwap if use_vwap)

    Regime filter (data-driven):
        - Downtrend (regime == -1): block longs (longs against trend are net losers)
        - Uptrend/Ranging: allow both (shorts profitable in all regimes)

    Returns (enter_long, enter_short).
    """
    vwap_long_ok = close > vwap if use_vwap else True
    vwap_short_ok = close < vwap if use_vwap else True

    # Regime gate: block longs in downtrend only
    regime_long_ok = regime != -1 if use_regime else True

    enter_long = (
        armed_long
        and has_red_pb
        and in_session
        and is_flat
        and vwap_long_ok
        and regime_long_ok
    )

    enter_short = (
        armed_short
        and has_green_pb
        and in_session
        and is_flat
        and vwap_short_ok
    )

    return enter_long, enter_short
