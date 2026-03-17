"""
Gap Breakout — Backtest Runner

Runs the Mabe Gap Breakout strategy on a single ticker or multiple tickers.
Handles gap/RVOL pre-filtering, data loading, and report generation.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

import backtrader as bt
import pandas as pd
import yaml

from backtest.gap_orb_strategy import GapBreakoutStrategy
from backtest.analyzers import PropFirmAnalyzer, TradeDurationAnalyzer
from engine.gap import compute_gap_series, compute_rvol_daily
from data.fetch_equity import fetch_daily, fetch_intraday

logger = logging.getLogger(__name__)


def load_config(config_path: str | Path = "config/gap_breakout.yaml") -> dict:
    """Load gap breakout configuration from YAML."""
    with open(config_path) as f:
        return yaml.safe_load(f)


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


def run_gap_backtest(
    ticker: str,
    config_path: str | Path = "config/gap_breakout.yaml",
    start_date: str | None = None,
    end_date: str | None = None,
    initial_capital: float = 100000.0,
    interval: str = "5m",
    plot: bool = False,
    return_strategy: bool = False,
) -> dict | tuple:
    """
    Run a Gap Breakout backtest on a single ticker.

    Args:
        ticker: Stock symbol (e.g., "AAPL").
        config_path: Path to gap_breakout.yaml.
        start_date: Backtest start date (YYYY-MM-DD).
        end_date: Backtest end date (YYYY-MM-DD).
        initial_capital: Starting capital.
        interval: Intraday bar interval ("1m", "5m", "15m").
        plot: Whether to generate matplotlib plot.

    Returns:
        Dictionary with backtest results and metrics.
    """
    config = load_config(config_path)
    gap_cfg = config["gap_filter"]
    orb_cfg = config["orb"]
    risk_cfg = config["risk"]
    costs_cfg = config["costs"]
    sess_cfg = config["session"]

    # --- Fetch data ---
    # Daily data for gap/RVOL computation
    daily_start = start_date or "2024-01-01"
    daily_end = end_date or datetime.now().strftime("%Y-%m-%d")

    df_daily = fetch_daily(ticker, daily_start, daily_end,
                           cache_dir=config["data"]["cache_dir"])
    if df_daily.empty:
        logger.error(f"No daily data for {ticker}")
        return {"error": f"No data for {ticker}"}

    # Compute gap stats for reporting
    gap_pcts = compute_gap_series(df_daily)
    rvols = compute_rvol_daily(df_daily, lookback_days=gap_cfg["rvol_lookback_days"])

    # Count qualifying gap days
    qualifying_days = (
        (gap_pcts.abs() >= gap_cfg["gap_threshold_pct"])
        & (rvols >= gap_cfg["rvol_threshold"])
        & (df_daily["close"].shift(1) >= gap_cfg["price_floor"])
    ).sum()

    logger.info(f"{ticker}: {qualifying_days} qualifying gap days in period")

    # --- Fetch intraday data ---
    # yfinance limits: 5m data = last 60 days
    df_intraday = fetch_intraday(
        ticker, period="60d", interval=interval,
        cache_dir=config["data"]["cache_dir"],
    )
    if df_intraday.empty:
        logger.error(f"No intraday data for {ticker}")
        return {"error": f"No intraday data for {ticker}"}

    # --- Setup Cerebro ---
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)

    # Equity commission model
    comm = EquityCommission(
        commission=costs_cfg["commission_per_share"],
        min_commission=costs_cfg["min_commission"],
    )
    cerebro.broker.addcommissioninfo(comm)
    cerebro.broker.set_slippage_perc(costs_cfg["slippage_pct"] / 100.0)

    # Process orders on close (match live execution)
    cerebro.broker.set_coc(True)

    # Create data feed
    data_feed = bt.feeds.PandasData(
        dataname=df_intraday,
        datetime=None,  # Use index
        open="open",
        high="high",
        low="low",
        close="close",
        volume="volume",
        openinterest=-1,
    )
    cerebro.adddata(data_feed, name=ticker)

    # Add strategy
    cerebro.addstrategy(
        GapBreakoutStrategy,
        range_minutes=orb_cfg["range_minutes"],
        open_hour=orb_cfg["open_hour"],
        open_minute=orb_cfg["open_minute"],
        last_entry_hour=orb_cfg["last_entry_hour"],
        last_entry_minute=orb_cfg["last_entry_minute"],
        flatten_hour=orb_cfg["flatten_hour"],
        flatten_minute=orb_cfg["flatten_minute"],
        atr_period=risk_cfg["sl_atr_period"],
        sl_atr_mult=risk_cfg["sl_atr_mult"],
        rr_ratio=orb_cfg["rr_ratio"],
        time_exit_mins=risk_cfg["time_exit_mins"],
        qty=risk_cfg["qty"],
        point_value=config["instrument"]["point_value"],
        tz_str=sess_cfg["tz"],
        ticker=ticker,
    )

    # Add analyzers
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.05)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(bt.analyzers.Returns, _name="returns")
    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")

    # Run
    logger.info(f"Running Gap Breakout backtest: {ticker}")
    results = cerebro.run()
    strat = results[0]

    # Collect results
    sharpe = strat.analyzers.sharpe.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    duration = strat.analyzers.duration.get_analysis()

    final_value = cerebro.broker.getvalue()
    total_pnl = final_value - initial_capital

    report = {
        "strategy": "Mabe Gap Breakout",
        "version": "v1",
        "ticker": ticker,
        "run_timestamp": datetime.now().isoformat(),
        "config": {
            "initial_capital": initial_capital,
            "interval": interval,
            "gap_threshold_pct": gap_cfg["gap_threshold_pct"],
            "rvol_threshold": gap_cfg["rvol_threshold"],
            "range_minutes": orb_cfg["range_minutes"],
            "sl_atr_mult": risk_cfg["sl_atr_mult"],
            "time_exit_mins": risk_cfg["time_exit_mins"],
            "rr_ratio": orb_cfg["rr_ratio"],
        },
        "gap_stats": {
            "qualifying_gap_days": int(qualifying_days),
            "total_trading_days": len(df_daily),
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
        },
        "duration": {
            "avg_hours": round(duration.get("avg_duration_hours", 0), 1),
            "avg_winner_hours": round(duration.get("avg_winner_duration", 0), 1),
            "avg_loser_hours": round(duration.get("avg_loser_duration", 0), 1),
        },
    }

    # Log summary
    logger.info("=" * 50)
    logger.info(f"GAP BREAKOUT RESULTS — {ticker}")
    logger.info("=" * 50)
    logger.info(f"Total P&L: ${total_pnl:,.2f} ({report['performance']['total_return_pct']}%)")
    logger.info(f"Sharpe: {report['performance']['sharpe_ratio']}")
    logger.info(f"Trades: {report['trades']['total']} (Win rate: {report['trades']['win_rate']}%)")
    logger.info(f"Profit Factor: {report['trades']['profit_factor']}")
    logger.info(f"Max DD: ${report['performance']['max_drawdown_dollars']:,.2f}")
    logger.info(f"Avg Duration: {report['duration']['avg_hours']}h")
    logger.info(f"Qualifying Gap Days: {report['gap_stats']['qualifying_gap_days']}")

    if plot:
        cerebro.plot(style="candle")

    if return_strategy:
        return report, strat
    return report


def save_report(report: dict, output_dir: str | Path = "backtest_results"):
    """Save backtest report as JSON."""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    ticker = report.get("ticker", "unknown")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = output_path / f"gap_backtest_{ticker}_{timestamp}.json"

    with open(filename, "w") as f:
        json.dump(report, f, indent=2, default=str)

    logger.info(f"Report saved to {filename}")
    return filename


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    report = run_gap_backtest("AAPL")
    save_report(report)
