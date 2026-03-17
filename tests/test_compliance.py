"""
Unit tests for risk.compliance module.

Tests cover:
- DrawdownMonitor: kill switch at 90% of max DD, trailing HWM
- ConsistencyRuleChecker: single day > 30% of profits flagged
- ContractScaler: returns 5 below threshold, 10 above
"""

from datetime import date

import pytest

from risk.compliance import (
    DrawdownMonitor,
    ConsistencyRuleChecker,
    ConsistencyViolation,
    ContractScaler,
)


# ---------------------------------------------------------------------------
# DrawdownMonitor
# ---------------------------------------------------------------------------

class TestDrawdownMonitorKillSwitch:
    """Kill switch triggers at kill_switch_threshold * max_drawdown."""

    def test_drawdown_monitor_kill_switch(self):
        """Kill switch fires at 90% of $2,500 = $2,250 drawdown."""
        monitor = DrawdownMonitor(
            starting_balance=50_000.0,
            max_drawdown=2_500.0,
            kill_switch_threshold=0.90,
        )
        # Equity drops to exactly the kill-switch level:
        # peak = 50,000; kill_switch fires when DD >= 2,250
        # So equity <= 50,000 - 2,250 = 47,750

        # Still safe: equity = 47,800 (DD = 2,200 < 2,250)
        triggered = monitor.update(47_800.0)
        assert triggered is False, (
            "Kill switch should NOT fire at $2,200 drawdown (below 90% threshold)"
        )

        # At the boundary: equity = 47,750 (DD = 2,250 = 90%)
        triggered = monitor.update(47_750.0)
        assert triggered is True, (
            "Kill switch should fire at exactly $2,250 drawdown (90% of $2,500)"
        )

    def test_kill_switch_latches(self):
        """Once triggered, kill switch stays triggered even if equity recovers."""
        monitor = DrawdownMonitor(
            starting_balance=50_000.0,
            max_drawdown=2_500.0,
            kill_switch_threshold=0.90,
        )
        # Trigger the kill switch
        monitor.update(47_750.0)
        assert monitor.triggered is True

        # Equity recovers
        triggered = monitor.update(51_000.0)
        assert triggered is True, "Kill switch should remain latched"

    def test_trailing_high_water_mark(self):
        """Peak equity updates when equity rises above previous peak."""
        monitor = DrawdownMonitor(
            starting_balance=50_000.0,
            max_drawdown=2_500.0,
        )
        monitor.update(52_000.0)
        assert monitor.peak_equity == 52_000.0

        # Now the kill switch level is relative to the NEW peak
        # Kill at: 52,000 - 2,250 = 49,750
        triggered = monitor.update(49_800.0)
        assert triggered is False, "DD = 2,200 from new peak, below threshold"

        triggered = monitor.update(49_750.0)
        assert triggered is True, "DD = 2,250 from new peak, at threshold"

    def test_no_trigger_within_safe_zone(self):
        """Equity fluctuating within safe zone should not trigger."""
        monitor = DrawdownMonitor(
            starting_balance=50_000.0,
            max_drawdown=2_500.0,
            kill_switch_threshold=0.90,
        )
        for equity in [50_000, 49_500, 50_200, 49_000, 49_800, 48_500]:
            monitor.update(equity)

        # At 48,500: peak was 50,200, DD = 1,700, threshold = 2,250
        assert monitor.triggered is False

    def test_get_remaining_dd(self):
        """Remaining drawdown should be max_dd minus current drawdown."""
        monitor = DrawdownMonitor(
            starting_balance=50_000.0,
            max_drawdown=2_500.0,
        )
        monitor.update(49_000.0)  # DD = 1,000
        remaining = monitor.get_remaining_dd()
        assert remaining == pytest.approx(1_500.0)

    def test_get_state_snapshot(self):
        """get_state returns a complete DrawdownState."""
        monitor = DrawdownMonitor(
            starting_balance=50_000.0,
            max_drawdown=2_500.0,
            kill_switch_threshold=0.90,
        )
        monitor.update(49_000.0)  # DD = 1,000
        state = monitor.get_state()

        assert state.current_equity == 49_000.0
        assert state.peak_equity == 50_000.0
        assert state.current_drawdown == pytest.approx(1_000.0)
        assert state.remaining_drawdown == pytest.approx(1_500.0)
        assert state.kill_switch_triggered is False
        assert state.utilisation_pct == pytest.approx(40.0)

    def test_reset(self):
        """reset() clears triggered state and restores peak."""
        monitor = DrawdownMonitor(
            starting_balance=50_000.0,
            max_drawdown=2_500.0,
            kill_switch_threshold=0.90,
        )
        monitor.update(47_000.0)
        assert monitor.triggered is True

        monitor.reset()
        assert monitor.triggered is False
        assert monitor.peak_equity == 50_000.0

    def test_invalid_parameters(self):
        """Constructor rejects invalid parameters."""
        with pytest.raises(ValueError, match="starting_balance"):
            DrawdownMonitor(starting_balance=-1)
        with pytest.raises(ValueError, match="max_drawdown"):
            DrawdownMonitor(max_drawdown=0)
        with pytest.raises(ValueError, match="kill_switch_threshold"):
            DrawdownMonitor(kill_switch_threshold=1.5)


# ---------------------------------------------------------------------------
# ConsistencyRuleChecker
# ---------------------------------------------------------------------------

class TestConsistencyRuleViolation:
    """Single day > 30% of total profits should be flagged."""

    def test_consistency_rule_violation(self):
        """A day with 35% of profits should produce a violation."""
        checker = ConsistencyRuleChecker(max_day_pct=0.30)

        daily_pnl = {
            date(2025, 1, 6): 350.0,    # 35% of 1,000 total -> violation
            date(2025, 1, 7): 200.0,    # 20%
            date(2025, 1, 8): 150.0,    # 15%
            date(2025, 1, 9): 100.0,    # 10%
            date(2025, 1, 10): 200.0,   # 20%
        }
        # Total positive profit = 1,000
        # Day 1 = 350/1000 = 35% > 30% -> flagged

        violations = checker.check(daily_pnl)
        assert len(violations) == 1
        assert violations[0].day == date(2025, 1, 6)
        assert violations[0].day_pnl == 350.0
        assert violations[0].pct_of_total == pytest.approx(35.0)

    def test_consistency_compliant(self):
        """All days within 30% should be compliant."""
        checker = ConsistencyRuleChecker(max_day_pct=0.30)

        daily_pnl = {
            date(2025, 1, 6): 250.0,   # 25%
            date(2025, 1, 7): 250.0,   # 25%
            date(2025, 1, 8): 250.0,   # 25%
            date(2025, 1, 9): 250.0,   # 25%
        }
        assert checker.is_compliant(daily_pnl) is True

    def test_negative_days_ignored_in_numerator(self):
        """Negative days should not be flagged and should not reduce total."""
        checker = ConsistencyRuleChecker(max_day_pct=0.30)

        daily_pnl = {
            date(2025, 1, 6): 500.0,   # This is 50% of positive total (1000)
            date(2025, 1, 7): -200.0,  # Ignored in both numerator and denominator
            date(2025, 1, 8): 300.0,   # 30% -- exactly at boundary, not over
            date(2025, 1, 9): 200.0,   # 20%
        }
        # Total positive profit = 500 + 300 + 200 = 1,000
        # Day 1 = 500/1000 = 50% -> flagged

        violations = checker.check(daily_pnl)
        assert len(violations) == 1
        assert violations[0].day == date(2025, 1, 6)
        assert violations[0].pct_of_total == pytest.approx(50.0)

    def test_all_negative_days(self):
        """If all days are negative or zero, no violations."""
        checker = ConsistencyRuleChecker(max_day_pct=0.30)
        daily_pnl = {
            date(2025, 1, 6): -100.0,
            date(2025, 1, 7): -50.0,
            date(2025, 1, 8): 0.0,
        }
        assert checker.is_compliant(daily_pnl) is True

    def test_multiple_violations(self):
        """Multiple days can violate simultaneously."""
        checker = ConsistencyRuleChecker(max_day_pct=0.30)
        daily_pnl = {
            date(2025, 1, 6): 400.0,   # 40% of 1,000
            date(2025, 1, 7): 400.0,   # 40% of 1,000
            date(2025, 1, 8): 100.0,   # 10%
            date(2025, 1, 9): 100.0,   # 10%
        }
        violations = checker.check(daily_pnl)
        assert len(violations) == 2

    def test_exactly_at_boundary(self):
        """Exactly 30% should NOT be a violation (must be strictly > 30%)."""
        checker = ConsistencyRuleChecker(max_day_pct=0.30)
        daily_pnl = {
            date(2025, 1, 6): 300.0,   # 30% exactly
            date(2025, 1, 7): 300.0,
            date(2025, 1, 8): 400.0,   # 40% -> violation
        }
        violations = checker.check(daily_pnl)
        assert len(violations) == 1
        assert violations[0].day == date(2025, 1, 8)

    def test_invalid_max_day_pct(self):
        with pytest.raises(ValueError, match="max_day_pct"):
            ConsistencyRuleChecker(max_day_pct=0.0)
        with pytest.raises(ValueError, match="max_day_pct"):
            ConsistencyRuleChecker(max_day_pct=1.5)


# ---------------------------------------------------------------------------
# ContractScaler
# ---------------------------------------------------------------------------

class TestContractScaler:
    """Returns 5 below threshold, 10 at or above threshold."""

    def test_contract_scaler_below_threshold(self):
        """Below $52,600 threshold -> 5 contracts."""
        scaler = ContractScaler(
            max_contracts=10,
            reduced_contracts=5,
            starting_balance=50_000.0,
            max_trailing_drawdown=2_500.0,
            scaling_buffer=100.0,
        )
        # Threshold = 50,000 + 2,500 + 100 = 52,600
        assert scaler.scaling_threshold == pytest.approx(52_600.0)
        assert scaler.allowed_contracts(eod_balance=52_000.0) == 5

    def test_contract_scaler_above_threshold(self):
        """At or above $52,600 threshold -> 10 contracts."""
        scaler = ContractScaler(
            max_contracts=10,
            reduced_contracts=5,
            starting_balance=50_000.0,
            max_trailing_drawdown=2_500.0,
            scaling_buffer=100.0,
        )
        assert scaler.allowed_contracts(eod_balance=52_600.0) == 10
        assert scaler.allowed_contracts(eod_balance=55_000.0) == 10

    def test_contract_scaler_exactly_at_threshold(self):
        """Exactly at threshold should return max_contracts."""
        scaler = ContractScaler(
            max_contracts=10,
            reduced_contracts=5,
            starting_balance=50_000.0,
            max_trailing_drawdown=2_500.0,
            scaling_buffer=100.0,
        )
        assert scaler.allowed_contracts(eod_balance=52_600.0) == 10

    def test_contract_scaler_just_below_threshold(self):
        """One penny below threshold should return reduced."""
        scaler = ContractScaler(
            max_contracts=10,
            reduced_contracts=5,
            starting_balance=50_000.0,
            max_trailing_drawdown=2_500.0,
            scaling_buffer=100.0,
        )
        assert scaler.allowed_contracts(eod_balance=52_599.99) == 5

    def test_contract_scaler_custom_override(self):
        """Override starting_balance and max_dd for a one-off calculation."""
        scaler = ContractScaler(
            max_contracts=10,
            reduced_contracts=5,
            starting_balance=50_000.0,
            max_trailing_drawdown=2_500.0,
            scaling_buffer=100.0,
        )
        # Custom threshold = 100,000 + 5,000 + 100 = 105,100
        result = scaler.allowed_contracts(
            eod_balance=105_100.0,
            starting_balance=100_000.0,
            max_dd=5_000.0,
        )
        assert result == 10

        result_below = scaler.allowed_contracts(
            eod_balance=105_099.0,
            starting_balance=100_000.0,
            max_dd=5_000.0,
        )
        assert result_below == 5

    def test_contract_scaler_properties(self):
        """Verify public properties."""
        scaler = ContractScaler(
            max_contracts=10,
            reduced_contracts=5,
            starting_balance=50_000.0,
            max_trailing_drawdown=2_500.0,
            scaling_buffer=100.0,
        )
        assert scaler.max_contracts == 10
        assert scaler.reduced_contracts == 5
        assert scaler.scaling_threshold == 52_600.0

    def test_contract_scaler_invalid_params(self):
        """Constructor rejects invalid contract counts."""
        with pytest.raises(ValueError, match="max_contracts"):
            ContractScaler(max_contracts=0)
        with pytest.raises(ValueError, match="reduced_contracts"):
            ContractScaler(reduced_contracts=0)

    def test_contract_scaler_low_balance(self):
        """Very low balance still returns reduced_contracts (not zero)."""
        scaler = ContractScaler(
            max_contracts=10,
            reduced_contracts=5,
            starting_balance=50_000.0,
            max_trailing_drawdown=2_500.0,
            scaling_buffer=100.0,
        )
        assert scaler.allowed_contracts(eod_balance=10_000.0) == 5
