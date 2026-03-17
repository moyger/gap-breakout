"""
US Equity Commission Scheme for Backtrader.

Cost Model:
    Per-share commission: $0.005/share (IBKR-style)
    Minimum commission:   $1.00/order
    Slippage:             Configured separately via Cerebro broker

Usage:
    >>> import backtrader as bt
    >>> from backtest.commission import EquityCommission, configure_equity_costs
    >>>
    >>> cerebro = bt.Cerebro()
    >>> configure_equity_costs(cerebro)
"""

from __future__ import annotations

import backtrader as bt


class EquityCommission(bt.CommInfoBase):
    """Per-share commission model for US equities."""

    params = (
        ("commission", 0.005),      # Per share
        ("min_commission", 1.00),
        ("stocklike", True),
        ("commtype", bt.CommInfoBase.COMM_FIXED),
    )

    def _getcommission(self, size, price, pseudoexec):
        commission = abs(size) * self.p.commission
        return max(commission, self.p.min_commission)


def configure_equity_costs(
    cerebro: bt.Cerebro,
    commission_per_share: float = 0.005,
    min_commission: float = 1.00,
    slippage_pct: float = 0.05,
) -> bt.Cerebro:
    """
    Configure a Cerebro instance with US equity cost model.

    Args:
        cerebro: Cerebro instance to configure.
        commission_per_share: Per-share commission in dollars.
        min_commission: Minimum commission per order.
        slippage_pct: Slippage as percentage (0.05 = 0.05%).

    Returns:
        The configured Cerebro instance.
    """
    comminfo = EquityCommission(
        commission=commission_per_share,
        min_commission=min_commission,
    )
    cerebro.broker.addcommissioninfo(comminfo)
    cerebro.broker.set_slippage_perc(slippage_pct / 100.0)
    return cerebro
