"""
EMA Crossover — ETHUSD Backtest Runner
Runs the 9/21 EMA crossover strategy on ETHUSDT perpetual data.
Same infrastructure as run_ethusd.py but with EMACrossoverStrategy.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

import backtrader as bt
import yaml

from backtest.strategy_ema_crossover import EMACrossoverStrategy
from backtest.feeds import create_crypto_feeds
from backtest.commission import configure_crypto_perp_costs
from backtest.analyzers import TradeDurationAnalyzer

logger = logging.getLogger(__name__)


def load_eth_config(config_path: str | Path = "config/strategy_ethusd.yaml") -> dict:
    with open(config_path) as f:
        return yaml.safe_load(f)


def run_ema_crossover_backtest(
    initial_capital: float = 2500.0,
    leverage: int = 5,
    qty_override: float | None = None,
    session_override: bool | None = None,
    ema_fast: int = 9,
    ema_slow: int = 21,
    sl_atr_mult: float = 2.0,
    rr_ratio: float = 2.0,
    start_date: str | None = None,
    end_date: str | None = None,
    plot: bool = False,
) -> dict:
    """
    Run EMA crossover backtest on ETHUSDT perp data.

    Uses session/cost settings from strategy_ethusd.yaml for consistency
    with Trend Catcher comparison, but strategy params are passed directly.
    """
    config = load_eth_config()
    filters = config["filters"]
    instrument = config["instrument"]
    costs = config["costs"]

    qty = qty_override if qty_override is not None else 1.0
    use_sess = session_override if session_override is not None else filters["session_enabled"]

    # Initialize Cerebro
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)

    # Apply leveraged crypto perp cost model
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

    cerebro.adddata(data_1h)
    cerebro.adddata(data_5min)

    # Add EMA crossover strategy
    cerebro.addstrategy(
        EMACrossoverStrategy,
        ema_fast=ema_fast,
        ema_slow=ema_slow,
        atr_length=14,
        sl_atr_mult=sl_atr_mult,
        rr_ratio=rr_ratio,
        use_sess=use_sess,
        sess_start=filters["session_start"],
        sess_end=filters["session_end"],
        sess_tz=filters.get("session_tz", "UTC"),
        qty=qty,
        point_value=instrument["point_value"],
    )

    # Add analyzers
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.05)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(bt.analyzers.Returns, _name="returns")
    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")

    # Run
    results = cerebro.run()
    strat = results[0]

    # Collect results
    sharpe = strat.analyzers.sharpe.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    duration = strat.analyzers.duration.get_analysis()

    final_value = cerebro.broker.getvalue()
    total_pnl = final_value - initial_capital

    report = {
        "strategy": f"EMA Crossover {ema_fast}/{ema_slow}",
        "instrument": instrument["symbol"],
        "run_timestamp": datetime.now().isoformat(),
        "config": {
            "initial_capital": initial_capital,
            "leverage": leverage,
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "sl_atr_mult": sl_atr_mult,
            "rr_ratio": rr_ratio,
            "qty": qty,
            "session_filter": use_sess,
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
    print(f"  EMA CROSSOVER {ema_fast}/{ema_slow} BACKTEST — ETHUSDT")
    print("=" * 60)
    print(f"  Period:         {start_date or 'all'} -> {end_date or 'all'}")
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

    return report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    report = run_ema_crossover_backtest(
        start_date="2023-03-07",
        end_date="2026-03-07",
    )
