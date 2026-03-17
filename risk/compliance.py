"""
Prop firm compliance monitoring for Apex Trader Funding.

Implements the three compliance pillars from PRD sections 8.1-8.4:

1. **DrawdownMonitor** -- Trailing drawdown with a kill switch that fires
   at 90% of the maximum allowed drawdown ($2,250 of $2,500 on a $50K
   Apex account).

2. **ConsistencyRuleChecker** -- Ensures no single profitable day exceeds
   30% of total cumulative profits (Apex / TradeDay consistency rule).

3. **ContractScaler** -- Enforces Apex contract limits: 10 max on a $50K
   account, reduced to 5 when the end-of-day balance is below the
   scaling threshold (starting_balance + max_drawdown + $100 = $52,600).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional


# ---------------------------------------------------------------------------
# Drawdown Monitor
# ---------------------------------------------------------------------------

@dataclass
class DrawdownState:
    """Snapshot returned by :meth:`DrawdownMonitor.update`."""
    current_equity: float
    peak_equity: float
    current_drawdown: float      # always >= 0
    remaining_drawdown: float    # distance to hard limit
    kill_switch_triggered: bool
    utilisation_pct: float       # current_drawdown / max_drawdown * 100


class DrawdownMonitor:
    """Track equity vs. starting balance with an Apex-style trailing drawdown.

    Apex uses an **end-of-day trailing** drawdown.  The high-water mark
    (peak equity) is updated at EOD, and the account is violated if equity
    drops more than *max_drawdown* below that peak.

    The kill switch fires at a configurable *threshold* (default 90%) of
    the max drawdown to give the operator a safety buffer before the firm
    closes the account.

    Parameters
    ----------
    starting_balance : float
        Account starting balance (e.g. 50_000).
    max_drawdown : float
        Maximum trailing drawdown allowed by the prop firm (e.g. 2_500).
    kill_switch_threshold : float
        Fraction of *max_drawdown* at which the kill switch fires.
        Default ``0.90`` means the switch fires at $2,250 of drawdown on
        a $2,500 max.
    """

    def __init__(
        self,
        starting_balance: float = 50_000.0,
        max_drawdown: float = 2_500.0,
        kill_switch_threshold: float = 0.90,
    ) -> None:
        if starting_balance <= 0:
            raise ValueError(f"starting_balance must be positive, got {starting_balance}")
        if max_drawdown <= 0:
            raise ValueError(f"max_drawdown must be positive, got {max_drawdown}")
        if not 0.0 < kill_switch_threshold <= 1.0:
            raise ValueError(
                f"kill_switch_threshold must be in (0, 1], got {kill_switch_threshold}"
            )

        self._starting_balance: float = starting_balance
        self._max_drawdown: float = max_drawdown
        self._kill_switch_threshold: float = kill_switch_threshold
        self._kill_switch_level: float = max_drawdown * kill_switch_threshold

        self._peak_equity: float = starting_balance
        self._current_equity: float = starting_balance
        self._triggered: bool = False

    # -- read-only properties ------------------------------------------------

    @property
    def starting_balance(self) -> float:
        return self._starting_balance

    @property
    def max_drawdown(self) -> float:
        return self._max_drawdown

    @property
    def peak_equity(self) -> float:
        return self._peak_equity

    @property
    def current_equity(self) -> float:
        return self._current_equity

    @property
    def triggered(self) -> bool:
        """True once the kill switch has fired.  Stays latched until
        :meth:`reset` is called."""
        return self._triggered

    # -- core interface ------------------------------------------------------

    def update(self, equity: float) -> bool:
        """Process a new equity reading.

        Parameters
        ----------
        equity : float
            Current account equity.

        Returns
        -------
        bool
            True if the kill switch is triggered (either on this call or
            already latched from a previous call).
        """
        self._current_equity = equity

        # Trailing high-water mark
        if equity > self._peak_equity:
            self._peak_equity = equity

        drawdown = self._peak_equity - equity
        if drawdown < 0:
            drawdown = 0.0

        # Kill switch -- once triggered, stays triggered
        if drawdown >= self._kill_switch_level:
            self._triggered = True

        return self._triggered

    def get_remaining_dd(self) -> float:
        """Return how much drawdown capacity remains before the firm's
        hard limit (not the kill switch)."""
        used = self._peak_equity - self._current_equity
        if used < 0:
            used = 0.0
        return max(0.0, self._max_drawdown - used)

    def get_state(self) -> DrawdownState:
        """Return a full snapshot of current drawdown state."""
        dd = max(0.0, self._peak_equity - self._current_equity)
        utilisation = (dd / self._max_drawdown * 100.0) if self._max_drawdown > 0 else 0.0
        return DrawdownState(
            current_equity=self._current_equity,
            peak_equity=self._peak_equity,
            current_drawdown=dd,
            remaining_drawdown=self.get_remaining_dd(),
            kill_switch_triggered=self._triggered,
            utilisation_pct=round(utilisation, 2),
        )

    def reset(self, new_starting_balance: Optional[float] = None) -> None:
        """Reset the monitor, optionally with a new starting balance."""
        if new_starting_balance is not None:
            if new_starting_balance <= 0:
                raise ValueError(
                    f"new_starting_balance must be positive, got {new_starting_balance}"
                )
            self._starting_balance = new_starting_balance

        self._peak_equity = self._starting_balance
        self._current_equity = self._starting_balance
        self._triggered = False


# ---------------------------------------------------------------------------
# Consistency Rule Checker
# ---------------------------------------------------------------------------

@dataclass
class ConsistencyViolation:
    """Details of a single consistency-rule violation."""
    day: date
    day_pnl: float
    total_profit: float
    pct_of_total: float  # as a percentage, e.g. 35.2


class ConsistencyRuleChecker:
    """Enforce the Apex / TradeDay consistency rule.

    No single profitable day may account for more than *max_day_pct*
    (default 30%) of total cumulative profits.

    Parameters
    ----------
    max_day_pct : float
        Maximum fraction a single day's profit can represent of total
        profits.  Default ``0.30`` (30%).
    """

    def __init__(self, max_day_pct: float = 0.30) -> None:
        if not 0.0 < max_day_pct <= 1.0:
            raise ValueError(f"max_day_pct must be in (0, 1], got {max_day_pct}")
        self._max_day_pct: float = max_day_pct

    def check(self, daily_pnl: Dict[date, float]) -> List[ConsistencyViolation]:
        """Return a list of days that violate the consistency rule.

        Parameters
        ----------
        daily_pnl : dict
            Mapping of ``date`` to P&L (float).  Negative days are
            allowed and simply ignored for the numerator, but they do
            **not** reduce the denominator (total profit is the sum of
            all *positive* days only, per Apex rules).

        Returns
        -------
        list[ConsistencyViolation]
            One entry per flagged day, sorted by date.
        """
        total_profit = sum(pnl for pnl in daily_pnl.values() if pnl > 0)

        if total_profit <= 0:
            return []

        violations: List[ConsistencyViolation] = []
        for day, pnl in sorted(daily_pnl.items()):
            if pnl <= 0:
                continue
            pct = pnl / total_profit
            if pct > self._max_day_pct:
                violations.append(
                    ConsistencyViolation(
                        day=day,
                        day_pnl=pnl,
                        total_profit=total_profit,
                        pct_of_total=round(pct * 100.0, 2),
                    )
                )

        return violations

    def is_compliant(self, daily_pnl: Dict[date, float]) -> bool:
        """Return True if no day violates the consistency rule."""
        return len(self.check(daily_pnl)) == 0


# ---------------------------------------------------------------------------
# Contract Scaler
# ---------------------------------------------------------------------------

class ContractScaler:
    """Determine how many contracts are allowed under Apex scaling rules.

    Apex $50K account rules:
    - Maximum 10 contracts.
    - Below the scaling threshold, limited to 5 contracts.
    - Scaling threshold = starting_balance + max_trailing_drawdown + buffer.

    With defaults: $50,000 + $2,500 + $100 = $52,600.

    Parameters
    ----------
    max_contracts : int
        Absolute maximum contracts for the account tier.
    reduced_contracts : int
        Contract limit when below the scaling threshold.
    starting_balance : float
        Account starting balance.
    max_trailing_drawdown : float
        Prop firm trailing drawdown limit.
    scaling_buffer : float
        Dollar buffer added to determine the scaling threshold.
    """

    def __init__(
        self,
        max_contracts: int = 10,
        reduced_contracts: int = 5,
        starting_balance: float = 50_000.0,
        max_trailing_drawdown: float = 2_500.0,
        scaling_buffer: float = 100.0,
    ) -> None:
        if max_contracts < 1:
            raise ValueError(f"max_contracts must be >= 1, got {max_contracts}")
        if reduced_contracts < 1:
            raise ValueError(f"reduced_contracts must be >= 1, got {reduced_contracts}")

        self._max_contracts: int = max_contracts
        self._reduced_contracts: int = reduced_contracts
        self._scaling_threshold: float = (
            starting_balance + max_trailing_drawdown + scaling_buffer
        )

    @property
    def scaling_threshold(self) -> float:
        """EOD balance must be at or above this to unlock full contracts."""
        return self._scaling_threshold

    @property
    def max_contracts(self) -> int:
        return self._max_contracts

    @property
    def reduced_contracts(self) -> int:
        return self._reduced_contracts

    def allowed_contracts(
        self,
        eod_balance: float,
        starting_balance: Optional[float] = None,
        max_dd: Optional[float] = None,
    ) -> int:
        """Return the number of contracts permitted for the next session.

        Parameters
        ----------
        eod_balance : float
            End-of-day account balance.
        starting_balance : float, optional
            Override the starting balance for a one-off calculation.
            If provided together with *max_dd*, computes a custom
            threshold: ``starting_balance + max_dd + 100``.
        max_dd : float, optional
            Override the max drawdown for a one-off calculation.

        Returns
        -------
        int
            Number of contracts allowed (never less than 0).
        """
        if starting_balance is not None and max_dd is not None:
            threshold = starting_balance + max_dd + 100.0
        else:
            threshold = self._scaling_threshold

        if eod_balance >= threshold:
            return self._max_contracts
        else:
            return self._reduced_contracts
