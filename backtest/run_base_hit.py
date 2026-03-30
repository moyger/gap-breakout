"""
Base-Hit Alpha — Backtest Runner
Loads config, initializes Cerebro, runs backtest, generates report.

Usage:
    PYTHONPATH=. .venv/bin/python -m backtest.run_base_hit
"""

import json
import logging
from datetime import datetime
from pathlib import Path

import backtrader as bt
import yaml

from backtest.strategy_base_hit import BaseHitStrategy
from backtest.feeds import PandasDataFeed
from backtest.commission import configure_mnq_costs
from backtest.analyzers import PropFirmAnalyzer, TradeDurationAnalyzer
from data.fetch import load_data, resample

logger = logging.getLogger(__name__)


def load_config(config_path: str | Path = "config/strategy_base_hit.yaml") -> dict:
    with open(config_path) as f:
        return yaml.safe_load(f)


def create_base_hit_feeds(
    cache_dir: str | Path = "data/cache",
    bar_tf: str = "3min",
    start_date: str | None = None,
    end_date: str | None = None,
) -> PandasDataFeed:
    """
    Create a 3-min data feed for the base-hit strategy.

    Loads 1-min bars from cache and resamples to the target timeframe.
    """
    data = load_data(cache_dir=cache_dir, start_date=start_date, end_date=end_date)
    df_1min = data["1min"]

    # Resample to strategy timeframe (default 3min)
    tf_map = {"3min": "3min", "3T": "3min", "5min": "5min"}
    tf = tf_map.get(bar_tf, bar_tf)
    df_resampled = resample(df_1min, tf)

    # Map timeframe string to minutes for Backtrader compression
    compression_map = {"3min": 3, "5min": 5, "1min": 1}
    compression = compression_map.get(tf, 3)

    feed = PandasDataFeed(
        dataname=df_resampled,
        name=f"MNQ_{tf}",
        timeframe=bt.TimeFrame.Minutes,
        compression=compression,
    )
    return feed


def run_backtest(
    config_path: str | Path = "config/strategy_base_hit.yaml",
    start_date: str | None = None,
    end_date: str | None = None,
    initial_capital: float = 50000.0,
    plot: bool = False,
) -> dict:
    """
    Run a full backtest of the Base-Hit Alpha strategy.

    Returns dictionary with all backtest results and metrics.
    """
    config = load_config(config_path)
    bh = config["base_hit"]
    risk = config["risk"]
    session = config["session"]
    instrument = config["instrument"]

    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)

    # MNQ cost model ($1.94/RT all-in)
    configure_mnq_costs(cerebro)

    # Close-on-close for market orders
    cerebro.broker.set_coc(True)

    # Load data feed
    cache_dir = config.get("data", {}).get("cache_dir", "data/cache")
    bar_tf = config.get("data", {}).get("strategy_timeframe", "3min")
    data_feed = create_base_hit_feeds(
        cache_dir=cache_dir,
        bar_tf=bar_tf,
        start_date=start_date,
        end_date=end_date,
    )
    cerebro.adddata(data_feed)

    # Add strategy
    cerebro.addstrategy(
        BaseHitStrategy,
        # VWAP Reversion
        vwap_deviation=bh["vwap_deviation_threshold"],
        rsi_period=bh["rsi_period"],
        rsi_oversold=bh["rsi_oversold"],
        rsi_overbought=bh["rsi_overbought"],
        require_reversal=bh["reversal_bar_required"],
        require_volume=bh["volume_confirmation"],
        volume_lookback=bh["volume_lookback"],
        volume_mult=bh["volume_mult"],
        # ORB
        orb_enabled=bh["orb_enabled"],
        orb_start=bh["orb_start"],
        orb_end=bh["orb_end"],
        orb_cutoff=bh["orb_cutoff"],
        orb_min_range=bh["orb_min_range"],
        orb_max_range=bh["orb_max_range"],
        orb_buffer=bh["orb_buffer_points"],
        # Risk
        tp_points=risk["tp_points"],
        sl_points=risk["sl_points"],
        partial_exit_points=risk.get("partial_exit_points", 10),
        partial_exit_pct=risk.get("partial_exit_pct", 0.5),
        time_exit_bars=risk.get("time_exit_bars", 10),
        trail_after_partial=risk.get("trail_after_partial", True),
        max_daily_trades=risk["max_daily_trades"],
        max_daily_loss_points=risk["max_daily_loss_points"],
        max_consecutive_losses=risk["max_consecutive_losses"],
        pause_bars=risk["pause_bars"],
        qty=risk["qty"],
        # Session
        sess_start=session["active_start"],
        sess_end=session["active_end"],
        avoid_lunch=session["avoid_lunch"],
        lunch_start=session["lunch_start"],
        lunch_end=session["lunch_end"],
        sess_tz=session["timezone"],
        # Instrument
        point_value=instrument["point_value"],
    )

    # Analyzers
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.05)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(PropFirmAnalyzer, _name="prop_firm",
                        max_trailing_dd=config.get("prop_firm", {}).get("max_trailing_drawdown", 2500))
    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")

    # Run
    logger.info("Starting Base-Hit Alpha backtest...")
    results = cerebro.run()
    strat = results[0]

    # Collect results
    sharpe = strat.analyzers.sharpe.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    prop_firm = strat.analyzers.prop_firm.get_analysis()
    duration = strat.analyzers.duration.get_analysis()

    final_value = cerebro.broker.getvalue()
    total_pnl = final_value - initial_capital

    report = {
        "strategy": "Base-Hit Alpha",
        "version": "v1",
        "run_timestamp": datetime.now().isoformat(),
        "config": {
            "initial_capital": initial_capital,
            "start_date": start_date,
            "end_date": end_date,
            "bar_timeframe": bar_tf,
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
            "avg_minutes": round(duration.get("avg_duration_hours", 0) * 60, 1),
            "avg_winner_minutes": round(duration.get("avg_winner_duration", 0) * 60, 1),
            "avg_loser_minutes": round(duration.get("avg_loser_duration", 0) * 60, 1),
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

    # Print summary
    print("=" * 60)
    print("  BASE-HIT ALPHA — BACKTEST RESULTS")
    print("=" * 60)
    print(f"  Total P&L:      ${total_pnl:>10,.2f} ({report['performance']['total_return_pct']}%)")
    print(f"  Sharpe Ratio:   {report['performance']['sharpe_ratio']}")
    print(f"  Trades:         {report['trades']['total']} (Win rate: {report['trades']['win_rate']}%)")
    print(f"  Profit Factor:  {report['trades']['profit_factor']}")
    print(f"  Avg P&L/trade:  ${report['trades']['avg_pnl']:>8,.2f}")
    print(f"  Avg Winner:     ${report['trades']['avg_winner']:>8,.2f}")
    print(f"  Avg Loser:      ${report['trades']['avg_loser']:>8,.2f}")
    print(f"  Max Drawdown:   ${report['performance']['max_drawdown_dollars']:>8,.2f}")
    print(f"  Avg Duration:   {report['duration']['avg_minutes']:.0f} min")
    print(f"  Prop Firm OK:   {report['prop_firm']['is_consistent']}")
    print("=" * 60)

    if plot:
        cerebro.plot(style="candle")

    return report


def save_report(report: dict, output_dir: str | Path = "backtest_results"):
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = output_path / f"base_hit_{timestamp}.json"
    with open(filename, "w") as f:
        json.dump(report, f, indent=2, default=str)
    logger.info(f"Report saved to {filename}")
    return filename


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    report = run_backtest()
    save_report(report)
