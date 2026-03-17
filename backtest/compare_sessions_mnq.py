"""
Trend Catcher — MNQ Session Window Comparison
Tests 1H strategy across different trading sessions on MNQ futures.

Sessions (all times ET):
  US Open:          09:00–13:00  (current config session)
  London Open:      03:00–07:00  (European institutional flow)
  London-US Overlap: 08:00–12:00 (highest global volume)
  Asian Session:    20:00–02:00  (Tokyo/HK/Singapore, overnight)
  Combined:         08:00–13:00  (London overlap + US open)
"""

import logging
from pathlib import Path

import backtrader as bt
import yaml

from backtest.strategy import TrendCatcherStrategy
from backtest.feeds import PandasDataFeed
from backtest.commission import configure_mnq_costs
from backtest.analyzers import PropFirmAnalyzer, TradeDurationAnalyzer
from data.fetch import load_data, resample

logging.basicConfig(level=logging.WARNING)

# Session configs: (label, start_hhmm, end_hhmm)
SESSION_CONFIGS = {
    "US Open":    {"start": "0900", "end": "1300"},
    "London":     {"start": "0300", "end": "0700"},
    "Lon-US":     {"start": "0800", "end": "1200"},
    "Asian":      {"start": "2000", "end": "0200"},
    "Combined":   {"start": "0800", "end": "1300"},
}


def run_session_backtest(
    data_1h,
    data_5min,
    session_label: str,
    sess_start: str,
    sess_end: str,
    config: dict,
    initial_capital: float = 50_000.0,
) -> dict:
    """Run 1H backtest with a specific session window."""
    tc = config["trend_catcher"]
    filters = config["filters"]
    entry = config["entry"]
    risk = config["risk"]
    instrument = config["instrument"]

    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)
    configure_mnq_costs(cerebro)
    cerebro.broker.set_coc(True)

    cerebro.adddata(data_1h)
    cerebro.adddata(data_5min)

    cerebro.addstrategy(
        TrendCatcherStrategy,
        tc_len=tc["atr_length"],
        tc_mult=tc["atr_multiplier"],
        tc_smooth=tc["smoothing_period"],
        use_vwap=filters["vwap_enabled"],
        use_sess=True,
        sess_start=sess_start,
        sess_end=sess_end,
        sess_tz="America/New_York",
        max_wait=entry["max_wait_bars"],
        sl_mode=risk["sl_mode"],
        sl_atr_mult=risk["sl_atr_mult"],
        sl_fixed=risk["sl_fixed_dollars"],
        rr_ratio=risk["rr_ratio"],
        use_trail=risk["trail_after_1r"],
        point_value=instrument["point_value"],
        qty=risk["qty"],
        use_vol_filter=filters.get("volume_filter", False),
        vol_ma_period=filters.get("volume_ma_period", 50),
        vol_threshold=filters.get("volume_threshold", 1.0),
        use_regime=filters.get("regime_filter", False),
        regime_sma_period=filters.get("regime_sma_period", 50),
        regime_slope_period=filters.get("regime_slope_period", 10),
        regime_up_threshold=filters.get("regime_up_threshold", 0.002),
        regime_dn_threshold=filters.get("regime_dn_threshold", -0.002),
    )

    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.05)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")
    cerebro.addanalyzer(PropFirmAnalyzer, _name="prop_firm",
                        max_trailing_dd=config.get("prop_firm", {}).get("max_trailing_drawdown", 2500))

    results = cerebro.run()
    strat = results[0]

    sharpe = strat.analyzers.sharpe.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    duration = strat.analyzers.duration.get_analysis()
    prop_firm = strat.analyzers.prop_firm.get_analysis()

    final_value = cerebro.broker.getvalue()
    total_pnl = final_value - initial_capital

    return {
        "session": session_label,
        "window": f"{sess_start[:2]}:{sess_start[2:]}-{sess_end[:2]}:{sess_end[2:]} ET",
        "total_pnl": round(total_pnl, 2),
        "return_pct": round(total_pnl / initial_capital * 100, 2),
        "sharpe": sharpe.get("sharperatio", None),
        "max_dd_pct": round(drawdown.get("max", {}).get("drawdown", 0), 1),
        "max_dd_usd": round(drawdown.get("max", {}).get("moneydown", 0), 2),
        "trades": duration.get("total_trades", 0),
        "win_rate": round(duration.get("win_rate", 0) * 100, 1),
        "profit_factor": round(duration.get("profit_factor", 0), 2),
        "avg_pnl": round(duration.get("avg_pnl", 0), 2),
        "avg_winner": round(duration.get("avg_winner_pnl", 0), 2),
        "avg_loser": round(duration.get("avg_loser_pnl", 0), 2),
        "avg_duration_hrs": round(duration.get("avg_duration_hours", 0), 1),
        "prop_firm_compliant": prop_firm.get("is_consistent", True),
        "max_trailing_dd": round(prop_firm.get("max_trailing_dd", 0), 2),
    }


def main():
    INITIAL_CAPITAL = 50_000.0
    QTY = 2  # From config

    print("Loading MNQ 1-min data...")
    config_path = "config/strategy.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    data = load_data(symbol="MNQ", cache_dir="data/cache")
    df_1h = data["1h"]
    df_5min = data["5min"]

    print(f"Loaded 1H bars: {len(df_1h):,} | 5-min bars: {len(df_5min):,}")
    print(f"Date range: {df_1h.index[0]} → {df_1h.index[-1]}")
    print(f"Settings: ${INITIAL_CAPITAL:,.0f} capital, {QTY} contracts/trade")
    print(f"Cost model: MNQ $1.94/RT all-in (Tradovate + CME + 1 tick slippage)\n")

    results = []

    for label, sess in SESSION_CONFIGS.items():
        print(f"Running {label} ({sess['start']}-{sess['end']} ET)...", flush=True)
        try:
            # Re-create feeds for each run (Backtrader consumes them)
            data_1h = PandasDataFeed(
                dataname=df_1h, name="MNQ_1H",
                timeframe=bt.TimeFrame.Minutes, compression=60,
            )
            data_5min_feed = PandasDataFeed(
                dataname=df_5min, name="MNQ_5min",
                timeframe=bt.TimeFrame.Minutes, compression=5,
            )

            result = run_session_backtest(
                data_1h=data_1h,
                data_5min=data_5min_feed,
                session_label=label,
                sess_start=sess["start"],
                sess_end=sess["end"],
                config=config,
                initial_capital=INITIAL_CAPITAL,
            )
            results.append(result)
            print(f"  → {result['trades']} trades, PF {result['profit_factor']}, "
                  f"P&L ${result['total_pnl']:,.2f}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"  → FAILED: {e}")

    # Print comparison table
    print("\n" + "=" * 120)
    print(f"  SESSION COMPARISON — 1H Trend Catcher | MNQ (Micro Nasdaq) | Tradovate $1.94/RT all-in")
    print(f"  {df_1h.index[0].date()} → {df_1h.index[-1].date()} | Capital ${INITIAL_CAPITAL:,.0f} | {QTY} contracts/trade")
    print("=" * 120)

    header = (f"{'Session':<10} {'Window':<16} {'P&L':>10} {'Ret%':>7} {'Sharpe':>7} "
              f"{'Trades':>7} {'WR%':>6} {'PF':>6} {'MaxDD%':>7} {'MaxDD$':>9} {'AvgPnL':>9} "
              f"{'AvgWin':>9} {'AvgLoss':>9} {'AvgDur':>6}")
    print(header)
    print("-" * 120)

    for r in results:
        sharpe_str = f"{r['sharpe']:.2f}" if r['sharpe'] is not None else "N/A"
        print(
            f"{r['session']:<10} "
            f"{r['window']:<16} "
            f"${r['total_pnl']:>9,.2f} "
            f"{r['return_pct']:>6.1f}% "
            f"{sharpe_str:>7} "
            f"{r['trades']:>7} "
            f"{r['win_rate']:>5.1f}% "
            f"{r['profit_factor']:>5.2f} "
            f"{r['max_dd_pct']:>6.1f}% "
            f"${r['max_dd_usd']:>8,.2f} "
            f"${r['avg_pnl']:>8,.2f} "
            f"${r['avg_winner']:>8,.2f} "
            f"${r['avg_loser']:>8,.2f} "
            f"{r['avg_duration_hrs']:>5.1f}h"
        )

    print("=" * 120)

    if results:
        best = max(results, key=lambda r: r["profit_factor"])
        print(f"\n  Best by Profit Factor: {best['session']} (PF {best['profit_factor']})")

        # Prop firm compliance summary
        print("\n  Prop Firm Compliance (Apex $50K):")
        for r in results:
            status = "PASS" if r["prop_firm_compliant"] else "FAIL"
            dd_status = "PASS" if r["max_trailing_dd"] < 2500 else "FAIL"
            print(f"    {r['session']:<10} Consistency: {status}  |  Max Trailing DD: ${r['max_trailing_dd']:,.2f} ({dd_status})")


if __name__ == "__main__":
    main()
