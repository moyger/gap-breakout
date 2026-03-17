"""
Trend Catcher — ETHUSD Backtest Runner
Loads ETHUSDT config, fetches Binance data, runs backtest with crypto cost model.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

import backtrader as bt
import yaml

from backtest.strategy import TrendCatcherStrategy
from backtest.feeds import create_crypto_feeds
from backtest.commission import configure_crypto_costs, configure_crypto_perp_costs
from backtest.analyzers import TradeDurationAnalyzer

logger = logging.getLogger(__name__)


def load_config(config_path: str | Path = "config/strategy_ethusd.yaml") -> dict:
    with open(config_path) as f:
        return yaml.safe_load(f)


def run_ethusd_backtest(
    config_path: str | Path = "config/strategy_ethusd.yaml",
    start_date: str | None = None,
    end_date: str | None = None,
    initial_capital: float = 2000.0,
    leverage: int = 5,
    qty_override: float | None = None,
    session_override: bool | None = None,
    plot: bool = False,
    return_strategy: bool = False,
) -> dict | tuple:
    """
    Run Trend Catcher backtest on ETHUSDT perp data.

    Args:
        config_path: Path to ETHUSD strategy config.
        start_date: Backtest start date (YYYY-MM-DD).
        end_date: Backtest end date (YYYY-MM-DD).
        initial_capital: Starting capital in USD.
        leverage: Leverage multiplier for margin calculation.
        qty_override: Override qty from config (ETH per trade).
        session_override: Override session filter (True/False). None = use config.
        plot: Whether to generate matplotlib plot.
        return_strategy: If True, return (report, strategy) tuple.

    Returns:
        Dictionary with all backtest results and metrics,
        or (report, strategy) tuple if return_strategy=True.
    """
    config = load_config(config_path)
    tc = config["trend_catcher"]
    filters = config["filters"]
    entry = config["entry"]
    risk = config["risk"]
    instrument = config["instrument"]
    costs = config["costs"]

    # Initialize Cerebro
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)

    # Apply leveraged crypto perp cost model (Bybit maker fees)
    configure_crypto_perp_costs(
        cerebro,
        commission_pct=costs["commission_pct"],
        slippage_bps=costs["slippage_bps"],
        leverage=leverage,
    )

    # Match Pine Script: process orders on close
    cerebro.broker.set_coc(True)

    # Load data feeds
    cache_dir = config.get("data", {}).get("cache_dir", "data/cache")
    data_1h, data_5min = create_crypto_feeds(
        symbol=instrument["symbol"],
        cache_dir=cache_dir,
        start_date=start_date,
        end_date=end_date,
    )

    # Add data feeds: 1H primary, 5-min secondary
    cerebro.adddata(data_1h)
    cerebro.adddata(data_5min)

    # Add strategy with parameters from config
    cerebro.addstrategy(
        TrendCatcherStrategy,
        tc_len=tc["atr_length"],
        tc_mult=tc["atr_multiplier"],
        tc_smooth=tc["smoothing_period"],
        use_vwap=filters["vwap_enabled"],
        use_sess=session_override if session_override is not None else filters["session_enabled"],
        sess_start=filters["session_start"],
        sess_end=filters["session_end"],
        sess_tz=filters.get("session_tz", "UTC"),
        max_wait=entry["max_wait_bars"],
        sl_mode=risk["sl_mode"],
        sl_atr_mult=risk["sl_atr_mult"],
        sl_fixed=risk["sl_fixed_dollars"],
        rr_ratio=risk["rr_ratio"],
        use_trail=risk["trail_after_1r"],
        point_value=instrument["point_value"],
        qty=qty_override if qty_override is not None else risk["qty"],
        use_vol_filter=filters.get("volume_filter", False),
        vol_ma_period=filters.get("volume_ma_period", 50),
        vol_threshold=filters.get("volume_threshold", 1.0),
        use_regime=filters.get("regime_filter", False),
        regime_sma_period=filters.get("regime_sma_period", 50),
        regime_slope_period=filters.get("regime_slope_period", 10),
        regime_up_threshold=filters.get("regime_up_threshold", 0.002),
        regime_dn_threshold=filters.get("regime_dn_threshold", -0.002),
        max_dd_pct=risk.get("max_drawdown_pct", 0),
    )

    # Add analyzers
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.05)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(bt.analyzers.Returns, _name="returns")
    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")

    # Run
    logger.info(f"Starting ETHUSD backtest (capital: ${initial_capital:,.0f})...")
    results = cerebro.run()
    strat = results[0]

    # Collect results
    sharpe = strat.analyzers.sharpe.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    trades = strat.analyzers.trades.get_analysis()
    returns = strat.analyzers.returns.get_analysis()
    duration = strat.analyzers.duration.get_analysis()

    final_value = cerebro.broker.getvalue()
    total_pnl = final_value - initial_capital

    report = {
        "strategy": "Trend Catcher",
        "instrument": instrument["symbol"],
        "version": "v1",
        "run_timestamp": datetime.now().isoformat(),
        "config": {
            "initial_capital": initial_capital,
            "start_date": start_date,
            "end_date": end_date,
            "commission_pct": costs["commission_pct"],
            "slippage_bps": costs["slippage_bps"],
        },
        "performance": {
            "final_equity": round(final_value, 2),
            "total_pnl": round(total_pnl, 2),
            "total_return_pct": round(total_pnl / initial_capital * 100, 2),
            "sharpe_ratio": sharpe.get("sharperatio", None),
            "max_drawdown_pct": drawdown.get("max", {}).get("drawdown", 0),
            "max_drawdown_dollars": drawdown.get("max", {}).get("moneydown", 0),
        },
        "trades": {
            "total": duration.get("total_trades", 0),
            "winners": duration.get("winners", 0),
            "losers": duration.get("losers", 0),
            "win_rate": round(duration.get("win_rate", 0) * 100, 1),
            "profit_factor": round(duration.get("profit_factor", 0), 2),
            "avg_pnl": round(duration.get("avg_pnl", 0), 2),
            "avg_winner": round(duration.get("avg_winner_pnl", 0), 2),
            "avg_loser": round(duration.get("avg_loser_pnl", 0), 2),
        },
        "duration": {
            "avg_hours": round(duration.get("avg_duration_hours", 0), 1),
            "avg_winner_hours": round(duration.get("avg_winner_duration", 0), 1),
            "avg_loser_hours": round(duration.get("avg_loser_duration", 0), 1),
        },
    }

    # Print summary
    print("\n" + "=" * 60)
    print(f"  ETHUSD BACKTEST RESULTS — Trend Catcher v1")
    print("=" * 60)
    print(f"  Period:         {start_date or 'all'} → {end_date or 'all'}")
    print(f"  Capital:        ${initial_capital:,.0f}")
    print(f"  Final Equity:   ${final_value:,.2f}")
    print(f"  Total P&L:      ${total_pnl:,.2f} ({report['performance']['total_return_pct']}%)")
    print(f"  Sharpe Ratio:   {report['performance']['sharpe_ratio']}")
    print(f"  Max Drawdown:   ${report['performance']['max_drawdown_dollars']:,.2f} ({report['performance']['max_drawdown_pct']:.1f}%)")
    print("-" * 60)
    print(f"  Total Trades:   {report['trades']['total']}")
    print(f"  Win Rate:       {report['trades']['win_rate']}%")
    print(f"  Profit Factor:  {report['trades']['profit_factor']}")
    print(f"  Avg P&L:        ${report['trades']['avg_pnl']:,.2f}")
    print(f"  Avg Winner:     ${report['trades']['avg_winner']:,.2f}")
    print(f"  Avg Loser:      ${report['trades']['avg_loser']:,.2f}")
    print("-" * 60)
    print(f"  Avg Duration:   {report['duration']['avg_hours']}h")
    print(f"  Avg Winner:     {report['duration']['avg_winner_hours']}h")
    print(f"  Avg Loser:      {report['duration']['avg_loser_hours']}h")
    print("=" * 60)

    if plot:
        cerebro.plot(style="candle")

    if return_strategy:
        return report, strat
    return report


def save_report(report: dict, output_dir: str | Path = "backtest_results"):
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = output_path / f"ethusd_backtest_{timestamp}.json"

    with open(filename, "w") as f:
        json.dump(report, f, indent=2, default=str)

    logger.info(f"Report saved to {filename}")
    print(f"\nReport saved to {filename}")
    return filename


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    # Step 1: Fetch data if not cached
    from data.fetch_binance import fetch_binance_spot_1min
    print("Fetching ETHUSDT 1-min data from Binance...")
    fetch_binance_spot_1min("ETHUSDT", "2025-03-06", "2026-03-06")

    # Step 2: Run backtest
    report = run_ethusd_backtest(
        start_date="2025-03-06",
        end_date="2026-03-06",
    )
    save_report(report)
