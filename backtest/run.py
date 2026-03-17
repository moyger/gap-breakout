"""
Trend Catcher — Backtest Runner
Loads config, initializes Cerebro, runs backtest, generates report.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

import backtrader as bt
import yaml

from backtest.strategy import TrendCatcherStrategy
from backtest.feeds import create_feeds
from backtest.commission import configure_mnq_costs
from backtest.analyzers import PropFirmAnalyzer, TradeDurationAnalyzer
from edgerunner.analyzers import EquityCurveAnalyzer
from edgerunner.tearsheet import generate_tearsheet

logger = logging.getLogger(__name__)


def load_config(config_path: str | Path = "config/strategy.yaml") -> dict:
    """Load strategy configuration from YAML."""
    with open(config_path) as f:
        return yaml.safe_load(f)


def run_backtest(
    config_path: str | Path = "config/strategy.yaml",
    start_date: str | None = None,
    end_date: str | None = None,
    initial_capital: float = 50000.0,
    plot: bool = False,
    return_strategy: bool = False,
) -> dict | tuple:
    """
    Run a full backtest of the Trend Catcher strategy.

    Args:
        config_path: Path to strategy.yaml.
        start_date: Backtest start date (YYYY-MM-DD).
        end_date: Backtest end date (YYYY-MM-DD).
        initial_capital: Starting capital.
        plot: Whether to generate matplotlib plot.

    Returns:
        Dictionary with all backtest results and metrics.
    """
    config = load_config(config_path)
    tc = config["trend_catcher"]
    filters = config["filters"]
    entry = config["entry"]
    risk = config["risk"]
    instrument = config["instrument"]

    # Initialize Cerebro
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)

    # Apply MNQ cost model
    configure_mnq_costs(cerebro)

    # Match Pine Script: process orders on close
    cerebro.broker.set_coc(True)

    # Load data feeds
    cache_dir = config.get("data", {}).get("cache_dir", "data/cache")
    data_1h, data_5min = create_feeds(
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
        use_sess=filters["session_enabled"],
        sess_start=filters["session_start"],
        sess_end=filters["session_end"],
        sess_tz=filters.get("session_tz", "America/New_York"),
        max_wait=entry["max_wait_bars"],
        sl_mode=risk["sl_mode"],
        sl_atr_mult=risk["sl_atr_mult"],
        sl_fixed=risk["sl_fixed_dollars"],
        rr_ratio=risk["rr_ratio"],
        use_trail=risk["trail_after_1r"],
        point_value=instrument["point_value"],
        qty=risk["qty"],
    )

    # Add analyzers
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.05)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(bt.analyzers.Returns, _name="returns")
    cerebro.addanalyzer(PropFirmAnalyzer, _name="prop_firm",
                        max_trailing_dd=config.get("prop_firm", {}).get("max_trailing_drawdown", 2500))
    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")
    cerebro.addanalyzer(EquityCurveAnalyzer, _name="equity_curve")

    # Run
    logger.info("Starting backtest...")
    results = cerebro.run()
    strat = results[0]

    # Collect results
    sharpe = strat.analyzers.sharpe.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    trades = strat.analyzers.trades.get_analysis()
    returns = strat.analyzers.returns.get_analysis()
    prop_firm = strat.analyzers.prop_firm.get_analysis()
    duration = strat.analyzers.duration.get_analysis()

    final_value = cerebro.broker.getvalue()
    total_pnl = final_value - initial_capital

    report = {
        "strategy": "Trend Catcher",
        "version": "v1",
        "run_timestamp": datetime.now().isoformat(),
        "config": {
            "initial_capital": initial_capital,
            "start_date": start_date,
            "end_date": end_date,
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
        "prop_firm": {
            "max_trailing_dd": round(prop_firm.get("max_trailing_dd", 0), 2),
            "kill_switch_triggered": prop_firm.get("kill_switch_triggered", False),
            "is_consistent": prop_firm.get("is_consistent", True),
            "consistency_violations": len(prop_firm.get("consistency_violations", [])),
            "profitable_days": prop_firm.get("profitable_days", 0),
            "losing_days": prop_firm.get("losing_days", 0),
        },
    }

    # Log summary
    logger.info("=" * 50)
    logger.info("BACKTEST RESULTS")
    logger.info("=" * 50)
    logger.info(f"Total P&L: ${total_pnl:,.2f} ({report['performance']['total_return_pct']}%)")
    logger.info(f"Sharpe: {report['performance']['sharpe_ratio']}")
    logger.info(f"Trades: {report['trades']['total']} (Win rate: {report['trades']['win_rate']}%)")
    logger.info(f"Profit Factor: {report['trades']['profit_factor']}")
    logger.info(f"Max DD: ${report['performance']['max_drawdown_dollars']:,.2f}")
    logger.info(f"Avg Duration: {report['duration']['avg_hours']}h")
    logger.info(f"Prop Firm Compliant: {report['prop_firm']['is_consistent']}")

    # Generate HTML tearsheet
    tearsheet_path = generate_tearsheet(
        strat,
        strategy_name="Trend Catcher",
        prop_firm=True,
    )
    logger.info(f"Tearsheet: {tearsheet_path}")

    if plot:
        cerebro.plot(style="candle")

    if return_strategy:
        return report, strat
    return report


def save_report(report: dict, output_dir: str | Path = "backtest_results"):
    """Save backtest report as JSON."""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = output_path / f"backtest_{timestamp}.json"

    with open(filename, "w") as f:
        json.dump(report, f, indent=2, default=str)

    logger.info(f"Report saved to {filename}")
    return filename


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    report = run_backtest()
    save_report(report)
