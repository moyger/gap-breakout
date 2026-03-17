"""
Trend Catcher — Session Window Comparison
Tests 1H strategy across different trading sessions on Bybit USDT Perp.

Sessions (all times ET):
  US Open:          09:30–13:00  (current live session)
  London Open:      03:00–07:00  (European institutional flow)
  London-US Overlap: 08:00–12:00 (highest global volume)
  Asian Session:    20:00–02:00  (Tokyo/HK/Singapore)
"""

import logging
from pathlib import Path

import backtrader as bt
import pandas as pd
import yaml

from backtest.strategy import TrendCatcherStrategy
from backtest.feeds import PandasDataFeed
from backtest.commission import configure_crypto_perp_costs
from backtest.analyzers import TradeDurationAnalyzer

logging.basicConfig(level=logging.WARNING)

# Bybit fee tiers
BYBIT_MAKER_PCT = 0.0002
LIMIT_SLIPPAGE_BPS = 2

# Session configs: (label, start_hhmm, end_hhmm)
SESSION_CONFIGS = {
    "US Open":    {"start": "0930", "end": "1300"},
    "London":     {"start": "0300", "end": "0700"},
    "Lon-US":     {"start": "0800", "end": "1200"},
    "Asian":      {"start": "2000", "end": "0200"},
    "Combined":   {"start": "0800", "end": "1300"},
}


def load_1min_data(
    symbol: str = "ETHUSDT",
    cache_dir: str = "data/cache",
    start_date: str = "2025-03-06",
    end_date: str = "2026-03-06",
) -> pd.DataFrame:
    cache_path = Path(cache_dir)
    parquet_files = sorted(cache_path.glob(f"{symbol}_1min_*.parquet"))
    if not parquet_files:
        raise FileNotFoundError(f"No cached data for {symbol} in {cache_path}")
    # Pick file with widest date range
    best_file = parquet_files[-1]
    best_span = 0
    for f in parquet_files:
        parts = f.stem.replace(f"{symbol}_1min_", "").split("_")
        if len(parts) == 2:
            try:
                d0 = pd.Timestamp(parts[0])
                d1 = pd.Timestamp(parts[1])
                span = (d1 - d0).days
                if span > best_span:
                    best_span = span
                    best_file = f
            except ValueError:
                continue
    df = pd.read_parquet(best_file)
    if start_date:
        df = df.loc[start_date:]
    if end_date:
        df = df.loc[:end_date]
    return df


def resample(df_1min: pd.DataFrame, tf: str) -> pd.DataFrame:
    if tf == "1min":
        return df_1min.copy()
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df_1min.resample(tf).agg(agg).dropna()


def run_session_backtest(
    df_1min: pd.DataFrame,
    session_label: str,
    sess_start: str,
    sess_end: str,
    config: dict,
    initial_capital: float = 2_000.0,
    leverage: int = 5,
    qty: float = 1.0,
) -> dict:
    """Run 1H backtest with a specific session window."""
    tc = config["trend_catcher"]
    filters = config["filters"]
    entry = config["entry"]
    risk = config["risk"]
    instrument = config["instrument"]

    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)
    configure_crypto_perp_costs(
        cerebro,
        commission_pct=BYBIT_MAKER_PCT,
        slippage_bps=LIMIT_SLIPPAGE_BPS,
        leverage=leverage,
    )
    cerebro.broker.set_coc(True)

    # 1H primary feed
    df_1h = resample(df_1min, "1h")
    data_1h = PandasDataFeed(
        dataname=df_1h, name="ETH_1h",
        timeframe=bt.TimeFrame.Minutes, compression=60,
    )
    cerebro.adddata(data_1h)

    # 5-min pullback feed
    df_5min = resample(df_1min, "5min")
    data_5min = PandasDataFeed(
        dataname=df_5min, name="ETH_5min",
        timeframe=bt.TimeFrame.Minutes, compression=5,
    )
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
        qty=qty,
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

    results = cerebro.run()
    strat = results[0]

    sharpe = strat.analyzers.sharpe.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    duration = strat.analyzers.duration.get_analysis()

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
    }


def main():
    INITIAL_CAPITAL = 2_000.0
    LEVERAGE = 5
    QTY = 1.0

    print("Loading ETHUSDT 1-min data...")
    config_path = "config/strategy_ethusd.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    df_1min = load_1min_data()
    print(f"Loaded {len(df_1min):,} 1-min bars")
    print(f"Settings: ${INITIAL_CAPITAL:,.0f} capital, {LEVERAGE}x leverage, {QTY} ETH/trade")
    print(f"Timeframe: 1H (best from TF comparison)\n")

    results = []

    for label, sess in SESSION_CONFIGS.items():
        print(f"Running {label} ({sess['start']}-{sess['end']} ET)...", flush=True)
        try:
            result = run_session_backtest(
                df_1min=df_1min,
                session_label=label,
                sess_start=sess["start"],
                sess_end=sess["end"],
                config=config,
                initial_capital=INITIAL_CAPITAL,
                leverage=LEVERAGE,
                qty=QTY,
            )
            results.append(result)
            print(f"  → {result['trades']} trades, PF {result['profit_factor']}, "
                  f"P&L ${result['total_pnl']:,.2f}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"  → FAILED: {e}")

    # Print comparison table
    print("\n" + "=" * 110)
    print(f"  SESSION COMPARISON — 1H Trend Catcher | Bybit USDT Perp (Maker 0.02%, Slippage 2bps)")
    print(f"  ETHUSDT | 2025-03-06 → 2026-03-06 | Capital ${INITIAL_CAPITAL:,.0f} | {LEVERAGE}x Leverage | {QTY} ETH/trade")
    print("=" * 110)

    header = (f"{'Session':<10} {'Window':<16} {'P&L':>10} {'Ret%':>7} {'Sharpe':>7} "
              f"{'Trades':>7} {'WR%':>6} {'PF':>6} {'MaxDD%':>7} {'AvgPnL':>9} {'AvgWin':>9} {'AvgLoss':>9}")
    print(header)
    print("-" * 110)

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
            f"${r['avg_pnl']:>8,.2f} "
            f"${r['avg_winner']:>8,.2f} "
            f"${r['avg_loser']:>8,.2f} "
        )

    print("=" * 110)

    if results:
        best = max(results, key=lambda r: r["profit_factor"])
        print(f"\n  Best by Profit Factor: {best['session']} (PF {best['profit_factor']})")


if __name__ == "__main__":
    main()
