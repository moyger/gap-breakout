"""
Unit tests for engine.signals module.

Tests cover:
- ArmedStateMachine: arm on bull/bear, expiry, cancellation
- check_entry_conditions: all-met, is_flat gate, VWAP filter, regime filter
"""

import pytest

from engine.signals import ArmedStateMachine, check_entry_conditions


# ---------------------------------------------------------------------------
# ArmedStateMachine
# ---------------------------------------------------------------------------

class TestArmedStateMachineArmOnBull:
    """switch_bull should arm long and cancel short."""

    def test_armed_state_arm_on_bull(self):
        asm = ArmedStateMachine()
        armed_long, armed_short = asm.update(
            bar_index=0,
            switch_bull=True,
            switch_bear=False,
            max_wait=5,
        )
        assert armed_long is True, "switch_bull should arm long"
        assert armed_short is False, "switch_bull should not arm short"

    def test_arm_on_bull_cancels_existing_short(self):
        asm = ArmedStateMachine()
        # First arm short
        asm.update(bar_index=0, switch_bull=False, switch_bear=True, max_wait=5)
        # Then switch_bull should cancel short and arm long
        armed_long, armed_short = asm.update(
            bar_index=1, switch_bull=True, switch_bear=False, max_wait=5,
        )
        assert armed_long is True
        assert armed_short is False


class TestArmedStateMachineArmOnBear:
    """switch_bear should arm short and cancel long."""

    def test_armed_state_arm_on_bear(self):
        asm = ArmedStateMachine()
        armed_long, armed_short = asm.update(
            bar_index=0,
            switch_bull=False,
            switch_bear=True,
            max_wait=5,
        )
        assert armed_short is True, "switch_bear should arm short"
        assert armed_long is False, "switch_bear should not arm long"

    def test_arm_on_bear_cancels_existing_long(self):
        asm = ArmedStateMachine()
        # First arm long
        asm.update(bar_index=0, switch_bull=True, switch_bear=False, max_wait=5)
        # Then switch_bear should cancel long and arm short
        armed_long, armed_short = asm.update(
            bar_index=1, switch_bull=False, switch_bear=True, max_wait=5,
        )
        assert armed_short is True
        assert armed_long is False


class TestArmedStateMachineExpire:
    """Armed state should expire after max_wait bars."""

    def test_armed_state_expire(self):
        asm = ArmedStateMachine()
        max_wait = 3

        # Arm long at bar 0
        asm.update(bar_index=0, switch_bull=True, switch_bear=False,
                   max_wait=max_wait)

        # Bars 1-3: still within max_wait, should stay armed
        for bar in range(1, max_wait + 1):
            armed_long, _ = asm.update(
                bar_index=bar, switch_bull=False, switch_bear=False,
                max_wait=max_wait,
            )
            assert armed_long is True, (
                f"Should still be armed at bar {bar} (waited {bar} bars, max_wait={max_wait})"
            )

        # Bar max_wait+1: now exceeds max_wait, should expire
        armed_long, _ = asm.update(
            bar_index=max_wait + 1, switch_bull=False, switch_bear=False,
            max_wait=max_wait,
        )
        assert armed_long is False, (
            f"Armed long should expire after {max_wait} bars"
        )

    def test_armed_short_expires(self):
        asm = ArmedStateMachine()
        max_wait = 2

        asm.update(bar_index=10, switch_bull=False, switch_bear=True,
                   max_wait=max_wait)

        # Bar 11, 12: still within window
        _, armed_short = asm.update(
            bar_index=12, switch_bull=False, switch_bear=False,
            max_wait=max_wait,
        )
        assert armed_short is True

        # Bar 13: exceeds max_wait
        _, armed_short = asm.update(
            bar_index=13, switch_bull=False, switch_bear=False,
            max_wait=max_wait,
        )
        assert armed_short is False


class TestArmedStateMachineCancel:
    """Opposite switch cancels the current armed state."""

    def test_armed_state_cancel_opposite(self):
        asm = ArmedStateMachine()
        # Arm long
        asm.update(bar_index=0, switch_bull=True, switch_bear=False, max_wait=5)
        # switch_bear cancels armed_long
        armed_long, armed_short = asm.update(
            bar_index=1, switch_bull=False, switch_bear=True, max_wait=5,
        )
        assert armed_long is False, "switch_bear should cancel armed_long"
        assert armed_short is True, "switch_bear should arm short"

    def test_cancel_short_on_bull_switch(self):
        asm = ArmedStateMachine()
        # Arm short
        asm.update(bar_index=0, switch_bull=False, switch_bear=True, max_wait=5)
        # switch_bull cancels armed_short
        armed_long, armed_short = asm.update(
            bar_index=1, switch_bull=True, switch_bear=False, max_wait=5,
        )
        assert armed_short is False, "switch_bull should cancel armed_short"
        assert armed_long is True


class TestArmedStateMachineReset:
    """reset() clears all armed state."""

    def test_reset_clears_state(self):
        asm = ArmedStateMachine()
        asm.update(bar_index=0, switch_bull=True, switch_bear=False, max_wait=5)
        assert asm.state.armed_long is True

        asm.reset()
        assert asm.state.armed_long is False
        assert asm.state.armed_short is False
        assert asm.state.armed_bar == 0


# ---------------------------------------------------------------------------
# check_entry_conditions
# ---------------------------------------------------------------------------

class TestEntryConditionsAllMet:
    """When all conditions are true, entry should fire."""

    def test_entry_conditions_all_met(self):
        enter_long, enter_short = check_entry_conditions(
            armed_long=True,
            armed_short=False,
            has_red_pb=True,
            has_green_pb=False,
            in_session=True,
            is_flat=True,
            close=105.0,
            vwap=100.0,
            use_vwap=True,
        )
        assert enter_long is True
        assert enter_short is False

    def test_short_entry_all_met(self):
        enter_long, enter_short = check_entry_conditions(
            armed_long=False,
            armed_short=True,
            has_red_pb=False,
            has_green_pb=True,
            in_session=True,
            is_flat=True,
            close=95.0,
            vwap=100.0,
            use_vwap=True,
        )
        assert enter_long is False
        assert enter_short is True


class TestEntryConditionsNotFlat:
    """is_flat=False should block all entries."""

    def test_entry_conditions_not_flat(self):
        enter_long, enter_short = check_entry_conditions(
            armed_long=True,
            armed_short=False,
            has_red_pb=True,
            has_green_pb=False,
            in_session=True,
            is_flat=False,     # <-- already in a position
            close=105.0,
            vwap=100.0,
            use_vwap=True,
        )
        assert enter_long is False, "Should not enter when not flat"
        assert enter_short is False

    def test_short_blocked_when_not_flat(self):
        enter_long, enter_short = check_entry_conditions(
            armed_long=False,
            armed_short=True,
            has_red_pb=False,
            has_green_pb=True,
            in_session=True,
            is_flat=False,
            close=95.0,
            vwap=100.0,
            use_vwap=True,
        )
        assert enter_short is False


class TestEntryConditionsVWAPFilter:
    """VWAP filter should block long when close < vwap."""

    def test_entry_conditions_vwap_filter(self):
        # close (95) is below vwap (100) -- long should be blocked
        enter_long, _ = check_entry_conditions(
            armed_long=True,
            armed_short=False,
            has_red_pb=True,
            has_green_pb=False,
            in_session=True,
            is_flat=True,
            close=95.0,
            vwap=100.0,
            use_vwap=True,
        )
        assert enter_long is False, (
            "Long entry should be blocked when close < vwap"
        )

    def test_vwap_filter_blocks_short_above_vwap(self):
        # close (105) is above vwap (100) -- short should be blocked
        _, enter_short = check_entry_conditions(
            armed_long=False,
            armed_short=True,
            has_red_pb=False,
            has_green_pb=True,
            in_session=True,
            is_flat=True,
            close=105.0,
            vwap=100.0,
            use_vwap=True,
        )
        assert enter_short is False, (
            "Short entry should be blocked when close > vwap"
        )

    def test_vwap_filter_disabled(self):
        """When use_vwap=False, VWAP should not block entries."""
        enter_long, _ = check_entry_conditions(
            armed_long=True,
            armed_short=False,
            has_red_pb=True,
            has_green_pb=False,
            in_session=True,
            is_flat=True,
            close=95.0,       # below VWAP
            vwap=100.0,
            use_vwap=False,   # <-- disabled
        )
        assert enter_long is True, (
            "Long should be allowed when VWAP filter is disabled"
        )

    def test_session_filter_blocks_entry(self):
        """Outside session should block entry even if all else is met."""
        enter_long, _ = check_entry_conditions(
            armed_long=True,
            armed_short=False,
            has_red_pb=True,
            has_green_pb=False,
            in_session=False,  # <-- outside session
            is_flat=True,
            close=105.0,
            vwap=100.0,
            use_vwap=True,
        )
        assert enter_long is False

    def test_no_pullback_blocks_entry(self):
        """Without pullback candle, entry should not fire."""
        enter_long, _ = check_entry_conditions(
            armed_long=True,
            armed_short=False,
            has_red_pb=False,  # <-- no pullback
            has_green_pb=False,
            in_session=True,
            is_flat=True,
            close=105.0,
            vwap=100.0,
            use_vwap=True,
        )
        assert enter_long is False


class TestEntryConditionsRegimeFilter:
    """Regime filter should block longs in downtrend."""

    def test_regime_blocks_long_in_downtrend(self):
        enter_long, _ = check_entry_conditions(
            armed_long=True, armed_short=False,
            has_red_pb=True, has_green_pb=False,
            in_session=True, is_flat=True,
            close=105.0, vwap=100.0, use_vwap=True,
            regime=-1, use_regime=True,
        )
        assert enter_long is False, "Long should be blocked in downtrend regime"

    def test_regime_allows_short_in_downtrend(self):
        _, enter_short = check_entry_conditions(
            armed_long=False, armed_short=True,
            has_red_pb=False, has_green_pb=True,
            in_session=True, is_flat=True,
            close=95.0, vwap=100.0, use_vwap=True,
            regime=-1, use_regime=True,
        )
        assert enter_short is True, "Short should be allowed in downtrend"

    def test_regime_allows_long_in_uptrend(self):
        enter_long, _ = check_entry_conditions(
            armed_long=True, armed_short=False,
            has_red_pb=True, has_green_pb=False,
            in_session=True, is_flat=True,
            close=105.0, vwap=100.0, use_vwap=True,
            regime=1, use_regime=True,
        )
        assert enter_long is True, "Long should be allowed in uptrend"

    def test_regime_allows_short_in_uptrend(self):
        _, enter_short = check_entry_conditions(
            armed_long=False, armed_short=True,
            has_red_pb=False, has_green_pb=True,
            in_session=True, is_flat=True,
            close=95.0, vwap=100.0, use_vwap=True,
            regime=1, use_regime=True,
        )
        assert enter_short is True, "Short should be allowed in uptrend (data-justified)"

    def test_regime_allows_both_in_ranging(self):
        enter_long, enter_short = check_entry_conditions(
            armed_long=True, armed_short=True,
            has_red_pb=True, has_green_pb=True,
            in_session=True, is_flat=True,
            close=100.0, vwap=100.0, use_vwap=False,
            regime=0, use_regime=True,
        )
        assert enter_long is True
        assert enter_short is True

    def test_regime_filter_disabled_allows_long_in_downtrend(self):
        enter_long, _ = check_entry_conditions(
            armed_long=True, armed_short=False,
            has_red_pb=True, has_green_pb=False,
            in_session=True, is_flat=True,
            close=105.0, vwap=100.0, use_vwap=True,
            regime=-1, use_regime=False,
        )
        assert enter_long is True, "Long should be allowed when regime filter disabled"
