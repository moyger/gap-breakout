"""
MNQ (Micro E-mini Nasdaq-100 Futures) Commission Scheme for Backtrader.

Edgerunner Platform -- Cost Model Engineer
Strategy: trend_catcher
Date: 2026-03-03

Contract Specifications (CME):
    Symbol:       MNQ
    Point value:  $2.00
    Tick size:    0.25 points
    Tick value:   $0.50 ($2.00 * 0.25)

All-In Cost Breakdown (per round-trip, per contract):
    Tradovate commission:       $0.62
    Exchange fees (CME+NFA+clr): $0.32
    ------------------------------------------
    Total fees:                 $0.94  (handled by this module)
    Slippage (1 tick/side):     $1.00  (handled by Cerebro broker slippage)
    ------------------------------------------
    Total all-in:               $1.94

IMPORTANT: Slippage is NOT part of the commission scheme. It is applied
separately via ``cerebro.broker.set_slippage_fixed()``. This class is
responsible only for brokerage commissions and exchange fees.

Usage:
    >>> import backtrader as bt
    >>> from backtest.commission import configure_mnq_costs
    >>>
    >>> cerebro = bt.Cerebro()
    >>> configure_mnq_costs(cerebro)
"""

from __future__ import annotations

import backtrader as bt


# ---------------------------------------------------------------------------
# MNQ Contract Constants
# ---------------------------------------------------------------------------

MNQ_POINT_VALUE: float = 2.0      # Dollars per point
MNQ_TICK_SIZE: float = 0.25       # Minimum price increment (points)
MNQ_TICK_VALUE: float = 0.50      # Dollars per tick ($2.00 * 0.25)

# Fee breakdown (per side, per contract)
# Pine Script uses commission_value=0.62 with cash_per_contract, which is PER SIDE.
# To match Pine parity: $0.62/side = $1.24/RT for commission alone.
# This is conservative vs Tradovate's actual $0.62/RT rate.
COMMISSION_PER_SIDE: float = 0.62    # Matches Pine Script commission_value=0.62
TOTAL_FEES_PER_RT: float = COMMISSION_PER_SIDE * 2  # $1.24

# Slippage assumption: 1 tick per side
SLIPPAGE_PER_SIDE_TICKS: int = 1
SLIPPAGE_PER_SIDE_POINTS: float = SLIPPAGE_PER_SIDE_TICKS * MNQ_TICK_SIZE  # 0.25
SLIPPAGE_PER_SIDE_DOLLARS: float = SLIPPAGE_PER_SIDE_TICKS * MNQ_TICK_VALUE  # $0.50
SLIPPAGE_PER_RT_DOLLARS: float = SLIPPAGE_PER_SIDE_DOLLARS * 2  # $1.00

# Total all-in cost per round-trip per contract
TOTAL_ALL_IN_PER_RT: float = TOTAL_FEES_PER_RT + SLIPPAGE_PER_RT_DOLLARS  # $1.94


class MNQCommission(bt.CommInfoBase):
    """
    Backtrader commission scheme for MNQ (Micro E-mini Nasdaq-100 Futures).

    This models the fixed cash-per-contract fee structure used by Tradovate
    for MNQ futures. It includes both brokerage commission and exchange fees
    but does NOT include slippage, which must be configured separately on
    the Cerebro broker.

    The commission is applied per contract on each side of the trade (entry
    and exit). Backtrader calls ``_getcommission`` once per order fill, so
    the per-side cost is half the round-trip total.

    Fee math (matching Pine Script parity):
        Per-side commission = $0.62 (matches Pine commission_value=0.62)
        Round-trip fees     = $1.24
        Per fill cost       = $0.62 * number_of_contracts

    Parameters
    ----------
    commission : float
        Per-side cash commission per contract. Defaults to half the
        round-trip total fees ($0.94 / 2 = $0.47).
    mult : float
        Contract multiplier (point value). For MNQ this is 2.0.
    stocklike : bool
        Must be False for futures instruments.
    commtype : int
        COMM_FIXED for cash-per-contract (not percentage of value).
    """

    params = (
        ("commission", COMMISSION_PER_SIDE),  # $0.62 per side per contract (matches Pine)
        ("mult", MNQ_POINT_VALUE),                 # $2.00 per point
        ("stocklike", False),                      # Futures, not equity
        ("commtype", bt.CommInfoBase.COMM_FIXED),  # Cash per contract
    )

    def _getcommission(
        self,
        size: float,
        price: float,
        pseudoexec: bool,
    ) -> float:
        """
        Calculate the commission for a given order fill.

        Backtrader calls this method once per fill (each side of a trade).
        We return a fixed dollar amount per contract regardless of fill
        price, since futures commissions are not price-dependent.

        Parameters
        ----------
        size : float
            Number of contracts in the fill. May be negative for sells;
            we use the absolute value.
        price : float
            Fill price in points. Not used for fixed commissions but
            required by the Backtrader interface.
        pseudoexec : bool
            If True, this is a margin check call, not a real execution.
            We return the same value either way so margin checks are
            conservative.

        Returns
        -------
        float
            Total commission in dollars for this fill.
        """
        return abs(size) * self.p.commission

    def getsize(self, price: float, cash: float) -> int:
        """
        Calculate the maximum number of contracts affordable.

        For futures, position sizing is governed by margin requirements,
        not the full notional value. This method returns how many
        contracts can be purchased given available cash, accounting for
        margin and commission costs.

        Parameters
        ----------
        price : float
            Current price in points.
        cash : float
            Available cash in the account.

        Returns
        -------
        int
            Maximum number of contracts.
        """
        # Delegate to the parent implementation which uses margin if set
        return super().getsize(price, cash)

    def getvaluesize(self, size: float, price: float) -> float:
        """
        Return the margin-based value of a position for cash checking.

        For futures, Backtrader's broker uses this to determine if there
        is enough cash to open a position. We delegate to the parent
        class which returns ``abs(size) * margin`` when margin is set,
        rather than the full notional value (size * price * mult).

        FIX for CRITICAL-7 (margin rejection): The original override
        returned the full notional value (e.g. $48,000 at MNQ 24000),
        which caused every entry order to be rejected with Margin status
        once the account dipped below the notional value. The parent
        class correctly uses the $1,500 margin per contract.

        Parameters
        ----------
        size : float
            Number of contracts (can be negative for short).
        price : float
            Current price in points.

        Returns
        -------
        float
            Margin-based position value in dollars.
        """
        return super().getvaluesize(size, price)

    def profitandloss(self, size: float, price: float, newprice: float) -> float:
        """
        Calculate unrealized P&L for a position.

        Parameters
        ----------
        size : float
            Number of contracts (positive = long, negative = short).
        price : float
            Entry price in points.
        newprice : float
            Current price in points.

        Returns
        -------
        float
            Unrealized profit/loss in dollars.
        """
        return size * (newprice - price) * self.p.mult


def configure_mnq_costs(
    cerebro: bt.Cerebro,
    margin: float = 1_500.0,
    slippage_fixed: float | None = None,
) -> bt.Cerebro:
    """
    Configure a Cerebro instance with the full MNQ cost model.

    This applies:
      1. The MNQCommission scheme (brokerage + exchange fees)
      2. Fixed slippage of 1 tick per side (0.25 points)
      3. Margin requirement per contract

    Parameters
    ----------
    cerebro : bt.Cerebro
        The Cerebro instance to configure. Modified in-place.
    margin : float, optional
        Initial margin requirement per contract in dollars.
        Defaults to $1,500 which is a conservative estimate for
        MNQ intraday margin at Tradovate. Adjust based on your
        broker's actual requirements. Set to None to disable
        margin checking (useful for backtests with explicit
        position sizing).
    slippage_fixed : float or None, optional
        Override the default slippage in points. If None (default),
        uses 1 tick = 0.25 points per side. Set to 0.0 to disable
        slippage (not recommended). Set to 0.50 for a conservative
        2-tick assumption.

    Returns
    -------
    bt.Cerebro
        The same Cerebro instance, for method chaining.

    Examples
    --------
    Basic usage with defaults:

        >>> cerebro = bt.Cerebro()
        >>> configure_mnq_costs(cerebro)
        >>> cerebro.adddata(data_feed)
        >>> cerebro.addstrategy(MyStrategy)
        >>> results = cerebro.run()

    Conservative 2-tick slippage with custom margin:

        >>> configure_mnq_costs(
        ...     cerebro,
        ...     margin=2_000.0,
        ...     slippage_fixed=0.50,
        ... )

    No margin checking (for strategies that size positions explicitly):

        >>> configure_mnq_costs(cerebro, margin=None)

    Notes
    -----
    Cost summary with default settings (per round-trip, per contract):

        Brokerage commission:    $0.62
        Exchange fees:           $0.32
        Slippage (1 tick/side):  $1.00
        ---------------------------------
        Total all-in:            $1.94

    For a strategy trading 10 contracts with 50 round-trips per day:
        Daily cost = 10 * 50 * $1.94 = $970.00

    This is why conservative cost modeling matters.
    """
    if slippage_fixed is None:
        slippage_fixed = SLIPPAGE_PER_SIDE_POINTS  # 0.25 points = 1 tick

    # Build the commission info object
    comminfo = MNQCommission()

    # Set margin if provided
    if margin is not None:
        comminfo.p.margin = margin

    # Apply commission scheme to the default data feed (index 0)
    # Using None as the key applies it as the default for all data feeds
    cerebro.broker.addcommissioninfo(comminfo)

    # Apply fixed slippage in price points (per side)
    # This models the 1-tick-per-side fill deviation
    cerebro.broker.set_slippage_fixed(
        fixed=slippage_fixed,
        slip_open=True,    # Apply slippage to market orders on open
        slip_match=True,   # Apply slippage even when the bar would match
        slip_out=True,     # Apply slippage to closing orders
    )

    return cerebro


# ---------------------------------------------------------------------------
# NKD (Nikkei 225 Dollar Futures) Contract Constants
# ---------------------------------------------------------------------------

NKD_POINT_VALUE: float = 5.0       # Dollars per point
NKD_TICK_SIZE: float = 5.0         # Minimum price increment (points)
NKD_TICK_VALUE: float = 25.0       # Dollars per tick ($5.00 * 5)

NKD_COMMISSION_PER_SIDE: float = 0.62
NKD_SLIPPAGE_PER_SIDE_POINTS: float = NKD_TICK_SIZE  # 5 points = 1 tick


class NKDCommission(bt.CommInfoBase):
    """Backtrader commission scheme for NKD (Nikkei 225 Dollar Futures)."""

    params = (
        ("commission", NKD_COMMISSION_PER_SIDE),
        ("mult", NKD_POINT_VALUE),
        ("stocklike", False),
        ("commtype", bt.CommInfoBase.COMM_FIXED),
    )

    def _getcommission(self, size, price, pseudoexec):
        return abs(size) * self.p.commission

    def profitandloss(self, size, price, newprice):
        return size * (newprice - price) * self.p.mult


def configure_nkd_costs(
    cerebro: bt.Cerebro,
    margin: float = 2_500.0,
    slippage_fixed: float | None = None,
) -> bt.Cerebro:
    """Configure NKD cost model: commission + slippage + margin."""
    if slippage_fixed is None:
        slippage_fixed = NKD_SLIPPAGE_PER_SIDE_POINTS  # 5 points = 1 tick

    comminfo = NKDCommission()
    if margin is not None:
        comminfo.p.margin = margin

    cerebro.broker.addcommissioninfo(comminfo)
    cerebro.broker.set_slippage_fixed(
        fixed=slippage_fixed,
        slip_open=True,
        slip_match=True,
        slip_out=True,
    )
    return cerebro


# ---------------------------------------------------------------------------
# Spot Crypto Commission (percentage-based)
# ---------------------------------------------------------------------------

CRYPTO_COMMISSION_PCT: float = 0.001   # 0.1% per side (Binance taker)
CRYPTO_SLIPPAGE_BPS: float = 5.0       # 5 basis points per side


class SpotCryptoCommission(bt.CommInfoBase):
    """
    Backtrader commission scheme for spot crypto (e.g., ETHUSDT on Binance).

    Commission is a percentage of trade value (not fixed cash per contract).
    Spot crypto has no margin — full notional is required.

    Fee math:
        Per-side commission = size * price * commission_pct
        Round-trip = 2 * size * price * commission_pct
    """

    params = (
        ("commission", CRYPTO_COMMISSION_PCT),  # 0.1% per side
        ("mult", 1.0),           # Spot: 1:1 price to value
        ("stocklike", True),     # Spot asset, not futures
        ("commtype", bt.CommInfoBase.COMM_PERC),  # Percentage of value
        ("percabs", True),       # commission param is absolute percentage (0.001 = 0.1%)
    )

    def _getcommission(self, size, price, pseudoexec):
        """Commission = abs(size) * price * pct."""
        return abs(size) * price * self.p.commission

    def profitandloss(self, size, price, newprice):
        return size * (newprice - price) * self.p.mult


def configure_crypto_costs(
    cerebro: bt.Cerebro,
    commission_pct: float = CRYPTO_COMMISSION_PCT,
    slippage_bps: float = CRYPTO_SLIPPAGE_BPS,
) -> bt.Cerebro:
    """
    Configure a Cerebro instance with spot crypto cost model.

    Args:
        cerebro: Cerebro instance to configure.
        commission_pct: Per-side commission as decimal (0.001 = 0.1%).
        slippage_bps: Per-side slippage in basis points.

    Returns:
        The configured Cerebro instance.

    Cost summary (per round-trip, 1 ETH at $3000):
        Commission: 2 * $3000 * 0.001 = $6.00
        Slippage:   2 * $3000 * 5/10000 = $3.00
        Total:      $9.00 (~0.3% round-trip)
    """
    comminfo = SpotCryptoCommission(commission=commission_pct)
    cerebro.broker.addcommissioninfo(comminfo)

    # Convert slippage from bps to percentage for Backtrader
    # Backtrader's set_slippage_perc uses decimal (0.0005 = 5 bps)
    slippage_pct = slippage_bps / 10000.0
    cerebro.broker.set_slippage_perc(
        perc=slippage_pct,
        slip_open=True,
        slip_match=True,
        slip_out=True,
    )

    return cerebro


# ---------------------------------------------------------------------------
# Perpetual Crypto Commission (leveraged, margin-based)
# ---------------------------------------------------------------------------

BYBIT_MAKER_PCT: float = 0.0002    # 0.02% per side (Bybit maker/limit)
BYBIT_TAKER_PCT: float = 0.00055   # 0.055% per side (Bybit market)
PERP_SLIPPAGE_BPS: float = 2.0     # Limit orders: minimal slippage


class PerpCryptoCommission(bt.CommInfoBase):
    """
    Backtrader commission scheme for leveraged crypto perpetuals (e.g., Bybit USDT-M).

    Uses futures-style margin (stocklike=False) so the broker only requires
    notional / leverage as margin, not the full position value. This allows
    backtesting with realistic capital and leverage settings.

    Fee math (1 ETH at $2,000, 5x leverage):
        Margin required:   $2,000 / 5 = $400
        Per-side commission = 1 * $2,000 * 0.0002 = $0.40
        Round-trip = $0.80
    """

    params = (
        ("commission", BYBIT_MAKER_PCT),  # 0.02% per side
        ("mult", 1.0),             # 1:1 price to value
        ("stocklike", False),      # Futures-style (margin, not full notional)
        ("commtype", bt.CommInfoBase.COMM_PERC),
        ("percabs", True),
        ("leverage", 5),           # Default 5x leverage
    )

    def _getcommission(self, size, price, pseudoexec):
        """Commission = abs(size) * price * pct."""
        return abs(size) * price * self.p.commission

    def getvaluesize(self, size, price):
        """Only require margin = notional / leverage for cash checks."""
        return abs(size) * price * self.p.mult / self.p.leverage

    def profitandloss(self, size, price, newprice):
        """Full P&L on the leveraged position."""
        return size * (newprice - price) * self.p.mult


def configure_crypto_perp_costs(
    cerebro: bt.Cerebro,
    commission_pct: float = BYBIT_MAKER_PCT,
    slippage_bps: float = PERP_SLIPPAGE_BPS,
    leverage: int = 5,
) -> bt.Cerebro:
    """
    Configure a Cerebro instance with leveraged crypto perpetual cost model.

    Args:
        cerebro: Cerebro instance to configure.
        commission_pct: Per-side commission as decimal (0.0002 = 0.02%).
        slippage_bps: Per-side slippage in basis points.
        leverage: Leverage multiplier (e.g., 5 for 5x).

    Returns:
        The configured Cerebro instance.
    """
    comminfo = PerpCryptoCommission(commission=commission_pct, leverage=leverage)
    cerebro.broker.addcommissioninfo(comminfo)

    slippage_pct = slippage_bps / 10000.0
    cerebro.broker.set_slippage_perc(
        perc=slippage_pct,
        slip_open=True,
        slip_match=True,
        slip_out=True,
    )

    return cerebro


def get_cost_summary() -> dict:
    """
    Return a dictionary summarizing the MNQ cost model parameters.

    Useful for logging, reporting, and cost analysis. All values are
    in US dollars per contract unless otherwise noted.

    Returns
    -------
    dict
        Cost model summary with all fee components and contract specs.
    """
    return {
        "instrument": "MNQ",
        "exchange": "CME",
        "broker": "Tradovate",
        "contract": {
            "point_value_usd": MNQ_POINT_VALUE,
            "tick_size_points": MNQ_TICK_SIZE,
            "tick_value_usd": MNQ_TICK_VALUE,
        },
        "fees_per_round_trip": {
            "commission_per_side_usd": COMMISSION_PER_SIDE,
            "total_fees_usd": TOTAL_FEES_PER_RT,
            "note": "Matches Pine Script commission_value=0.62 per side",
        },
        "slippage_per_round_trip": {
            "ticks_per_side": SLIPPAGE_PER_SIDE_TICKS,
            "points_per_side": SLIPPAGE_PER_SIDE_POINTS,
            "dollars_per_side": SLIPPAGE_PER_SIDE_DOLLARS,
            "total_slippage_usd": SLIPPAGE_PER_RT_DOLLARS,
        },
        "total_all_in_per_round_trip_usd": TOTAL_ALL_IN_PER_RT,
    }
