"""
Trend Catcher — Multi-Timeframe Comparison
Tests strategy on 1H, 30min, 15min, 5min, 1min with Bybit limit order fees.

Bybit USDT Perpetual fees:
  Maker (limit): 0.02% per side
  Taker (market): 0.055% per side
  Slippage (limit): ~2 bps per side (vs 5 bps for market)

Timeframe → Pullback TF mapping:
  1H  → 5min   (current, 12:1 ratio)
  30m → 5min   (6:1 ratio)
  15m → 3min   (5:1 ratio)
  5m  → 1min   (5:1 ratio)
  1m  → none   (pullback always True)
"""

import logging
import sys
from pathlib import Path

import backtrader as bt
import pandas as pd
import yaml

from backtest.strategy import TrendCatcherStrategy
from backtest.feeds import PandasDataFeed
from backtest.commission import configure_crypto_perp_costs
from backtest.analyzers import TradeDurationAnalyzer

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)


# Bybit fee tiers
BYBIT_MAKER_PCT = 0.0002    # 0.02% per side (limit orders)
BYBIT_TAKER_PCT = 0.00055   # 0.055% per side (market orders)
LIMIT_SLIPPAGE_BPS = 2       # Limit orders: minimal slippage
MARKET_SLIPPAGE_BPS = 5      # Market orders: moderate slippage

# Timeframe configs: (primary_tf, pullback_tf, primary_compression_min)
TIMEFRAME_CONFIGS = {
    "1H":   {"primary": "1h",    "pullback": "5min",  "compression": 60},
    "30m":  {"primary": "30min", "pullback": "5min",  "compression": 30},
    "15m":  {"primary": "15min", "pullback": "3min",  "compression": 15},
    "5m":   {"primary": "5min",  "pullback": "1min",  "compression": 5},
    "1m":   {"primary": "1min",  "pullback": None,    "compression": 1},
}


def load_1min_data(
    symbol: str = "ETHUSDT",
    cache_dir: str = "data/cache",
    start_date: str = "2025-03-06",
    end_date: str = "2026-03-06",
) -> pd.DataFrame:
    """Load cached 1-min parquet data."""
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
    """Resample 1-min bars to target timeframe."""
    if tf == "1min":
        return df_1min.copy()
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df_1min.resample(tf).agg(agg).dropna()


def create_feeds_for_tf(
    df_1min: pd.DataFrame,
    tf_config: dict,
) -> tuple[PandasDataFeed, PandasDataFeed | None]:
    """Create Backtrader data feeds for a given timeframe config."""
    primary_tf = tf_config["primary"]
    pullback_tf = tf_config["pullback"]
    compression = tf_config["compression"]

    df_primary = resample(df_1min, primary_tf)
    data_primary = PandasDataFeed(
        dataname=df_primary,
        name=f"ETH_{primary_tf}",
        timeframe=bt.TimeFrame.Minutes,
        compression=compression,
    )

    data_pullback = None
    if pullback_tf:
        df_pullback = resample(df_1min, pullback_tf)
        pb_compression = {"1min": 1, "3min": 3, "5min": 5}[pullback_tf]
        data_pullback = PandasDataFeed(
            dataname=df_pullback,
            name=f"ETH_{pullback_tf}",
            timeframe=bt.TimeFrame.Minutes,
            compression=pb_compression,
        )

    return data_primary, data_pullback


def run_single_backtest(
    df_1min: pd.DataFrame,
    tf_label: str,
    tf_config: dict,
    config: dict,
    commission_pct: float = BYBIT_MAKER_PCT,
    slippage_bps: float = LIMIT_SLIPPAGE_BPS,
    initial_capital: float = 2_000.0,
    leverage: int = 5,
    qty_override: float | None = None,
) -> dict:
    """Run backtest for a single timeframe."""
    tc = config["trend_catcher"]
    filters = config["filters"]
    entry = config["entry"]
    risk = config["risk"]
    instrument = config["instrument"]

    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)
    configure_crypto_perp_costs(
        cerebro,
        commission_pct=commission_pct,
        slippage_bps=slippage_bps,
        leverage=leverage,
    )
    cerebro.broker.set_coc(True)

    # Create feeds
    data_primary, data_pullback = create_feeds_for_tf(df_1min, tf_config)
    cerebro.adddata(data_primary)
    if data_pullback is not None:
        cerebro.adddata(data_pullback)

    # Scale max_wait by timeframe ratio relative to 1H
    # At 1H, max_wait=10 means 10 hours. Scale proportionally.
    compression = tf_config["compression"]
    bars_per_hour = 60 // compression
    scaled_max_wait = entry["max_wait_bars"] * bars_per_hour

    # Scale volume MA period similarly
    scaled_vol_ma = filters.get("volume_ma_period", 50) * bars_per_hour

    cerebro.addstrategy(
        TrendCatcherStrategy,
        tc_len=tc["atr_length"],
        tc_mult=tc["atr_multiplier"],
        tc_smooth=tc["smoothing_period"],
        use_vwap=filters["vwap_enabled"],
        use_sess=filters["session_enabled"],
        sess_start=filters["session_start"],
        sess_end=filters["session_end"],
        sess_tz=filters.get("session_tz", "UTC"),
        max_wait=scaled_max_wait,
        sl_mode=risk["sl_mode"],
        sl_atr_mult=risk["sl_atr_mult"],
        sl_fixed=risk["sl_fixed_dollars"],
        rr_ratio=risk["rr_ratio"],
        use_trail=risk["trail_after_1r"],
        point_value=instrument["point_value"],
        qty=qty_override if qty_override is not None else risk["qty"],
        use_vol_filter=filters.get("volume_filter", False),
        vol_ma_period=scaled_vol_ma,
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
        "timeframe": tf_label,
        "commission": f"{commission_pct * 100:.3f}%",
        "slippage_bps": slippage_bps,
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
    # --- Settings ---
    INITIAL_CAPITAL = 2_000.0
    LEVERAGE = 5
    QTY = 1.0  # 1 ETH per trade

    print("Loading ETHUSDT 1-min data...")
    config_path = "config/strategy_ethusd.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    df_1min = load_1min_data()
    print(f"Loaded {len(df_1min):,} 1-min bars")
    print(f"Settings: ${INITIAL_CAPITAL:,.0f} capital, {LEVERAGE}x leverage, {QTY} ETH/trade\n")

    results = []

    for tf_label, tf_config in TIMEFRAME_CONFIGS.items():
        print(f"Running {tf_label} backtest (Bybit maker 0.02%, slippage 2bps)...", flush=True)
        try:
            result = run_single_backtest(
                df_1min=df_1min,
                tf_label=tf_label,
                tf_config=tf_config,
                config=config,
                commission_pct=BYBIT_MAKER_PCT,
                slippage_bps=LIMIT_SLIPPAGE_BPS,
                initial_capital=INITIAL_CAPITAL,
                leverage=LEVERAGE,
                qty_override=QTY,
            )
            results.append(result)
            print(f"  → {result['trades']} trades, PF {result['profit_factor']}, "
                  f"P&L ${result['total_pnl']:,.2f}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"  → FAILED: {e}")

    # Print comparison table
    print("\n" + "=" * 100)
    print(f"  MULTI-TIMEFRAME COMPARISON — Bybit USDT Perp (Maker 0.02%, Slippage 2bps)")
    print(f"  ETHUSDT | 2025-03-06 → 2026-03-06 | Capital ${INITIAL_CAPITAL:,.0f} | {LEVERAGE}x Leverage | {QTY} ETH/trade")
    print("=" * 100)

    header = f"{'TF':<6} {'P&L':>10} {'Ret%':>7} {'Sharpe':>7} {'Trades':>7} {'WR%':>6} {'PF':>6} {'MaxDD%':>7} {'AvgPnL':>9} {'AvgWin':>9} {'AvgLoss':>9} {'AvgDur':>7}"
    print(header)
    print("-" * 100)

    for r in results:
        sharpe_str = f"{r['sharpe']:.2f}" if r['sharpe'] is not None else "N/A"
        print(
            f"{r['timeframe']:<6} "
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
            f"{r['avg_duration_hrs']:>6.1f}h"
        )

    print("=" * 100)

    # Find best
    if results:
        best = max(results, key=lambda r: r["profit_factor"])
        print(f"\n  Best by Profit Factor: {best['timeframe']} (PF {best['profit_factor']})")


if __name__ == "__main__":
    main()
