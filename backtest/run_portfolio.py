"""
Portfolio Gap Breakout — Backtest Runner

Two-phase approach:
  Phase 1: Scan daily data → build gap calendar → identify qualifying tickers
  Phase 2: Fetch intraday data for qualifiers only → run portfolio backtest

Usage:
    python -m backtest.run_portfolio
    python -m backtest.run_portfolio --universe nasdaq100
    python -m backtest.run_portfolio --universe AAPL,TSLA,NVDA,META,AMZN
    python -m backtest.run_portfolio --max-positions 3 --alloc equal_weight
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import datetime
from pathlib import Path

import backtrader as bt
import pandas as pd
import yaml

from backtest.portfolio_strategy import PortfolioGapBreakoutStrategy
from backtest.analyzers import TradeDurationAnalyzer, PortfolioAnalyzer
from engine.gap import build_gap_calendar
from data.fetch_equity import (
    fetch_daily,
    fetch_intraday,
    fetch_multiple_daily,
    get_sp500_tickers,
    get_nasdaq100_tickers,
)

logger = logging.getLogger(__name__)


def load_config(config_path: str | Path = "config/gap_breakout.yaml") -> dict:
    with open(config_path) as f:
        return yaml.safe_load(f)


class EquityCommission(bt.CommInfoBase):
    """Per-share commission model for US equities."""
    params = (
        ("commission", 0.005),
        ("min_commission", 1.00),
        ("stocklike", True),
        ("commtype", bt.CommInfoBase.COMM_FIXED),
    )

    def _getcommission(self, size, price, pseudoexec):
        commission = abs(size) * self.p.commission
        return max(commission, self.p.min_commission)


def get_universe(universe: str) -> list[str]:
    """Resolve universe name to list of tickers."""
    if universe == "sp500":
        return get_sp500_tickers()
    elif universe == "nasdaq100":
        return get_nasdaq100_tickers()
    else:
        return [t.strip().upper() for t in universe.split(",")]


def fetch_intraday_batch(
    tickers: list[str],
    interval: str = "5m",
    period: str = "60d",
    cache_dir: str = "data/cache",
    batch_size: int = 5,
    pause_secs: float = 2.0,
) -> dict[str, pd.DataFrame]:
    """
    Fetch intraday data for multiple tickers with rate-limit handling.

    Batches requests to avoid yfinance throttling.
    """
    result = {}
    total = len(tickers)

    for i in range(0, total, batch_size):
        batch = tickers[i:i + batch_size]
        batch_num = i // batch_size + 1
        total_batches = (total + batch_size - 1) // batch_size
        logger.info(f"Fetching intraday batch {batch_num}/{total_batches}: {batch}")

        for ticker in batch:
            try:
                df = fetch_intraday(
                    ticker, period=period, interval=interval,
                    cache_dir=cache_dir,
                )
                if not df.empty:
                    result[ticker] = df
            except Exception as e:
                logger.warning(f"Failed to fetch intraday for {ticker}: {e}")

        # Pause between batches to avoid rate limits
        if i + batch_size < total:
            time.sleep(pause_secs)

    return result


def run_portfolio_backtest(
    config_path: str | Path = "config/gap_breakout.yaml",
    universe: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    initial_capital: float | None = None,
    interval: str = "5m",
    max_positions: int | None = None,
    alloc_mode: str | None = None,
    plot: bool = False,
) -> dict:
    """
    Run a portfolio-level Gap Breakout backtest.

    Phase 1: Build gap calendar from daily data.
    Phase 2: Backtest with intraday data for qualifying tickers.
    """
    config = load_config(config_path)
    gap_cfg = config["gap_filter"]
    orb_cfg = config["orb"]
    risk_cfg = config["risk"]
    costs_cfg = config["costs"]
    sess_cfg = config["session"]
    portfolio_cfg = config.get("portfolio", {})

    # Apply overrides / defaults
    universe_name = universe or portfolio_cfg.get("universe",
                                                   config.get("scanner", {}).get("universe", "sp500"))
    capital = initial_capital or portfolio_cfg.get("initial_capital", 100_000.0)
    max_pos = max_positions or portfolio_cfg.get("max_positions", 5)
    alloc = alloc_mode or portfolio_cfg.get("alloc_mode", "equal_weight")
    max_alloc_pct = portfolio_cfg.get("max_alloc_pct", 0.20)
    rank_by = portfolio_cfg.get("rank_by", "gap_pct")
    top_n = portfolio_cfg.get("top_n_per_day", max_pos)

    daily_start = start_date or "2024-01-01"
    daily_end = end_date or datetime.now().strftime("%Y-%m-%d")

    # =========================================================
    # PHASE 1: Build gap calendar from daily data
    # =========================================================
    logger.info(f"Phase 1: Loading universe '{universe_name}'...")
    tickers = get_universe(universe_name)
    if not tickers:
        return {"error": "Could not load ticker universe"}
    logger.info(f"Universe has {len(tickers)} tickers")

    logger.info("Phase 1: Fetching daily data...")
    daily_data = fetch_multiple_daily(
        tickers, daily_start, daily_end,
        cache_dir=config["data"]["cache_dir"],
    )
    logger.info(f"Phase 1: Got daily data for {len(daily_data)} tickers")

    logger.info("Phase 1: Building gap calendar...")
    gap_calendar, qualifying_tickers = build_gap_calendar(
        tickers=list(daily_data.keys()),
        daily_data=daily_data,
        gap_threshold_pct=gap_cfg["gap_threshold_pct"],
        rvol_threshold=gap_cfg["rvol_threshold"],
        price_floor=gap_cfg["price_floor"],
        rvol_lookback=gap_cfg["rvol_lookback_days"],
        top_n_per_day=top_n,
        rank_by=rank_by,
    )

    total_gap_days = len(gap_calendar)
    logger.info(f"Phase 1: {total_gap_days} gap days found, "
                f"{len(qualifying_tickers)} unique tickers qualify")

    if not qualifying_tickers:
        logger.warning("No qualifying gap days found in period.")
        return {
            "strategy": "Mabe Gap Breakout (Portfolio)",
            "error": "No qualifying gap days",
            "gap_stats": {"gap_days": 0, "qualifying_tickers": 0},
        }

    # Log gap calendar summary
    for dt, candidates in sorted(gap_calendar.items())[:10]:
        tickers_str = ", ".join(f"{c['ticker']}({c['gap_pct']:+.1f}%)" for c in candidates)
        logger.info(f"  {dt}: {tickers_str}")
    if total_gap_days > 10:
        logger.info(f"  ... and {total_gap_days - 10} more gap days")

    # =========================================================
    # PHASE 2: Backtest with intraday data
    # =========================================================
    logger.info(f"Phase 2: Fetching intraday data for {len(qualifying_tickers)} tickers...")
    intraday_data = fetch_intraday_batch(
        tickers=sorted(qualifying_tickers),
        interval=interval,
        period="60d",
        cache_dir=config["data"]["cache_dir"],
    )
    logger.info(f"Phase 2: Got intraday data for {len(intraday_data)} tickers")

    if not intraday_data:
        return {"error": "No intraday data available for qualifying tickers"}

    # --- Setup Cerebro ---
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(capital)

    # Equity commission model
    comm = EquityCommission(
        commission=costs_cfg["commission_per_share"],
        min_commission=costs_cfg["min_commission"],
    )
    cerebro.broker.addcommissioninfo(comm)
    cerebro.broker.set_slippage_perc(costs_cfg["slippage_pct"] / 100.0)
    cerebro.broker.set_coc(True)

    # Add one data feed per qualifying ticker
    feed_count = 0
    for ticker in sorted(intraday_data.keys()):
        df = intraday_data[ticker]
        data_feed = bt.feeds.PandasData(
            dataname=df,
            datetime=None,
            open="open",
            high="high",
            low="low",
            close="close",
            volume="volume",
            openinterest=-1,
        )
        cerebro.adddata(data_feed, name=ticker)
        feed_count += 1

    logger.info(f"Phase 2: Added {feed_count} data feeds to Cerebro")

    # Add strategy
    cerebro.addstrategy(
        PortfolioGapBreakoutStrategy,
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
        max_positions=max_pos,
        alloc_mode=alloc,
        max_alloc_pct=max_alloc_pct,
        gap_calendar=gap_calendar,
        point_value=config["instrument"]["point_value"],
        tz_str=sess_cfg["tz"],
    )

    # Add analyzers
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.05)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")
    cerebro.addanalyzer(PortfolioAnalyzer, _name="portfolio",
                        gap_calendar=gap_calendar)

    # Run
    logger.info("Phase 2: Running portfolio backtest...")
    results = cerebro.run()
    strat = results[0]

    # Collect results
    sharpe = strat.analyzers.sharpe.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    duration = strat.analyzers.duration.get_analysis()
    portfolio = strat.analyzers.portfolio.get_analysis()

    final_value = cerebro.broker.getvalue()
    total_pnl = final_value - capital

    report = {
        "strategy": "Mabe Gap Breakout (Portfolio)",
        "version": "v1",
        "run_timestamp": datetime.now().isoformat(),
        "config": {
            "universe": universe_name,
            "initial_capital": capital,
            "max_positions": max_pos,
            "alloc_mode": alloc,
            "max_alloc_pct": max_alloc_pct,
            "interval": interval,
            "gap_threshold_pct": gap_cfg["gap_threshold_pct"],
            "rvol_threshold": gap_cfg["rvol_threshold"],
            "range_minutes": orb_cfg["range_minutes"],
            "sl_atr_mult": risk_cfg["sl_atr_mult"],
            "time_exit_mins": risk_cfg["time_exit_mins"],
            "rr_ratio": orb_cfg["rr_ratio"],
        },
        "gap_stats": {
            "gap_days_total": total_gap_days,
            "gap_days_traded": portfolio.get("gap_days_traded", 0),
            "gap_utilization_pct": portfolio.get("gap_utilization_pct", 0),
            "qualifying_tickers": len(qualifying_tickers),
            "tickers_traded": portfolio.get("unique_tickers_traded", 0),
        },
        "performance": {
            "final_equity": round(final_value, 2),
            "total_pnl": round(total_pnl, 2),
            "total_return_pct": round(total_pnl / capital * 100, 2),
            "sharpe_ratio": sharpe.get("sharperatio", None),
            "max_drawdown_pct": drawdown.get("max", {}).get("drawdown", 0),
            "max_drawdown_dollars": drawdown.get("max", {}).get("moneydown", 0),
        },
        "portfolio": {
            "max_simultaneous_positions": portfolio.get("max_simultaneous_positions", 0),
            "total_trades": portfolio.get("total_trades", 0),
            "per_ticker": portfolio.get("per_ticker", []),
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
    logger.info("=" * 60)
    logger.info("PORTFOLIO GAP BREAKOUT RESULTS")
    logger.info("=" * 60)
    logger.info(f"Total P&L: ${total_pnl:,.2f} ({report['performance']['total_return_pct']}%)")
    logger.info(f"Sharpe: {report['performance']['sharpe_ratio']}")
    logger.info(f"Trades: {report['trades']['total']} (Win rate: {report['trades']['win_rate']}%)")
    logger.info(f"Profit Factor: {report['trades']['profit_factor']}")
    logger.info(f"Max DD: ${report['performance']['max_drawdown_dollars']:,.2f}")
    logger.info(f"Max Simultaneous: {report['portfolio']['max_simultaneous_positions']} positions")
    logger.info(f"Gap Days: {report['gap_stats']['gap_days_traded']}/{report['gap_stats']['gap_days_total']} traded "
                f"({report['gap_stats']['gap_utilization_pct']}%)")
    logger.info(f"Tickers Traded: {report['gap_stats']['tickers_traded']}")

    if report["portfolio"]["per_ticker"]:
        logger.info("\nPer-Ticker Breakdown:")
        for t in report["portfolio"]["per_ticker"][:10]:
            logger.info(f"  {t['ticker']:<6} | {t['trades']} trades | P&L: ${t['pnl']:,.2f}")

    if plot:
        cerebro.plot(style="candle")

    return report


def save_report(report: dict, output_dir: str | Path = "backtest_results"):
    """Save portfolio backtest report as JSON."""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = output_path / f"portfolio_backtest_{timestamp}.json"

    with open(filename, "w") as f:
        json.dump(report, f, indent=2, default=str)

    logger.info(f"Report saved to {filename}")
    return filename


def main():
    parser = argparse.ArgumentParser(description="Portfolio Gap Breakout Backtester")
    parser.add_argument("--universe", type=str, default=None,
                        help="Ticker universe: sp500, nasdaq100, or comma-separated")
    parser.add_argument("--start", type=str, default=None, help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end", type=str, default=None, help="End date (YYYY-MM-DD)")
    parser.add_argument("--capital", type=float, default=None, help="Initial capital")
    parser.add_argument("--max-positions", type=int, default=None, help="Max simultaneous positions")
    parser.add_argument("--alloc", type=str, default=None,
                        choices=["equal_weight", "atr_parity"], help="Allocation mode")
    parser.add_argument("--interval", type=str, default="5m", help="Intraday interval")
    parser.add_argument("--config", type=str, default="config/gap_breakout.yaml")
    parser.add_argument("--plot", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%H:%M:%S",
    )

    report = run_portfolio_backtest(
        config_path=args.config,
        universe=args.universe,
        start_date=args.start,
        end_date=args.end,
        initial_capital=args.capital,
        interval=args.interval,
        max_positions=args.max_positions,
        alloc_mode=args.alloc,
        plot=args.plot,
    )

    if "error" not in report:
        save_report(report)


if __name__ == "__main__":
    main()
