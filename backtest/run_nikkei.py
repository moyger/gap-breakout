"""
Trend Catcher — Nikkei 225 Backtest & Apex Eval
Loads JPXJPY 1-min data from HistData, resamples to 1H/5min,
runs Trend Catcher with NKD cost model across multiple configs.

Data source: HistData.com JPX/JPY (spot/CFD) as proxy for NKD futures.
VWAP disabled (no volume in HistData). Session: Tokyo morning (18:00-21:00 ET).
"""

import logging
from collections import defaultdict
from pathlib import Path

import backtrader as bt
import pandas as pd

from backtest.strategy import TrendCatcherStrategy
from backtest.feeds import PandasDataFeed
from backtest.commission import configure_nkd_costs, NKD_POINT_VALUE
from backtest.analyzers import PropFirmAnalyzer, TradeDurationAnalyzer
from data.fetch import resample

logger = logging.getLogger(__name__)

# Apex constants (same eval rules regardless of instrument)
APEX_ACCOUNT_SIZE = 50_000.0
APEX_MAX_TRAILING_DD = 2_500.0
APEX_PROFIT_TARGET = 3_000.0

# Default Nikkei strategy params
NIKKEI_DEFAULTS = {
    "tc_len": 14,
    "tc_mult": 1.0,
    "tc_smooth": 5,
    "use_vwap": False,       # No volume in HistData
    "use_sess": True,
    "sess_tz": "America/New_York",
    "max_wait": 10,
    "sl_mode": "ATR",
    "sl_atr_mult": 2.5,
    "sl_fixed": 200.0,
    "use_trail": False,
    "point_value": NKD_POINT_VALUE,  # $5.00 per point
}


def load_nikkei_data(
    cache_dir: str | Path = "data/cache",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, pd.DataFrame]:
    """Load JPXJPY parquet and return 1min, 5min, 1h DataFrames."""
    cache_path = Path(cache_dir)
    files = sorted(cache_path.glob("JPXJPY_1min_*.parquet"))
    if not files:
        raise FileNotFoundError(
            f"No JPXJPY data in {cache_path}. "
            "Run the HistData download script first."
        )

    df = pd.read_parquet(files[-1])

    if start_date:
        df = df.loc[start_date:]
    if end_date:
        df = df.loc[:end_date]

    # HistData has zero volume — fill with 1 to avoid division errors
    if df["volume"].sum() == 0:
        df["volume"] = 1

    return {
        "1min": df,
        "5min": resample(df, "5min"),
        "1h": resample(df, "1h"),
    }


def create_nikkei_feeds(
    cache_dir: str | Path = "data/cache",
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[PandasDataFeed, PandasDataFeed]:
    """Create Backtrader feeds from JPXJPY data."""
    data = load_nikkei_data(cache_dir, start_date, end_date)

    data_1h = PandasDataFeed(
        dataname=data["1h"],
        name="NKD_1H",
        timeframe=bt.TimeFrame.Minutes,
        compression=60,
    )

    data_5min = PandasDataFeed(
        dataname=data["5min"],
        name="NKD_5min",
        timeframe=bt.TimeFrame.Minutes,
        compression=5,
    )

    return data_1h, data_5min


def run_single_config(
    qty: int,
    rr_ratio: float,
    label: str,
    sess_start: str = "1800",
    sess_end: str = "2100",
) -> dict:
    """Run one Nikkei backtest config."""
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(APEX_ACCOUNT_SIZE)
    configure_nkd_costs(cerebro)
    cerebro.broker.set_coc(True)

    data_1h, data_5min = create_nikkei_feeds()
    cerebro.adddata(data_1h)
    cerebro.adddata(data_5min)

    params = {**NIKKEI_DEFAULTS}
    params["sess_start"] = sess_start
    params["sess_end"] = sess_end
    params["rr_ratio"] = rr_ratio
    params["qty"] = qty

    cerebro.addstrategy(TrendCatcherStrategy, **params)
    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")

    logger.info(f"Running Nikkei config {label}: qty={qty}, rr={rr_ratio}, sess={sess_start}-{sess_end}")
    results = cerebro.run()
    strat = results[0]

    duration = strat.analyzers.duration.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    trades = duration.get("trades", [])
    final_equity = cerebro.broker.getvalue()

    return {
        "label": label,
        "qty": qty,
        "rr_ratio": rr_ratio,
        "trades": trades,
        "total_pnl": final_equity - APEX_ACCOUNT_SIZE,
        "final_equity": final_equity,
        "max_dd": drawdown.get("max", {}).get("moneydown", 0),
        "duration_analysis": duration,
    }


def simulate_apex_eod_dd(trades: list) -> dict:
    """Simulate Apex EOD trailing drawdown."""
    if not trades:
        return {"blown": True, "worst_cushion": 0, "days_to_pass": None,
                "final_balance": APEX_ACCOUNT_SIZE, "peak_balance": APEX_ACCOUNT_SIZE,
                "daily_log": []}

    daily_pnl = defaultdict(float)
    for t in trades:
        trade_date = t["exit_dt"].date() if hasattr(t["exit_dt"], "date") else t["exit_dt"]
        daily_pnl[trade_date] += t["pnl_net"]

    sorted_dates = sorted(daily_pnl.keys())
    balance = APEX_ACCOUNT_SIZE
    peak_balance = APEX_ACCOUNT_SIZE
    threshold = APEX_ACCOUNT_SIZE - APEX_MAX_TRAILING_DD
    blown = False
    blown_date = None
    passed = False
    pass_date = None
    worst_cushion = APEX_MAX_TRAILING_DD

    for d in sorted_dates:
        balance += daily_pnl[d]
        if balance > peak_balance:
            peak_balance = balance
            threshold = peak_balance - APEX_MAX_TRAILING_DD
        cushion = balance - threshold
        worst_cushion = min(worst_cushion, cushion)

        if balance <= threshold and not blown:
            blown = True
            blown_date = d
            break

        if not passed and (balance - APEX_ACCOUNT_SIZE) >= APEX_PROFIT_TARGET:
            passed = True
            pass_date = d

    days_to_pass = None
    if passed and pass_date:
        days_to_pass = sorted_dates.index(pass_date) + 1

    return {
        "blown": blown, "blown_date": blown_date,
        "passed": passed, "pass_date": pass_date,
        "days_to_pass": days_to_pass,
        "worst_cushion": worst_cushion,
        "final_balance": balance, "peak_balance": peak_balance,
    }


def find_best_30day_window(trades: list) -> dict:
    """Find rolling 30-trading-day windows that pass Apex eval."""
    if not trades:
        return {"found": False}

    daily_pnl = defaultdict(float)
    daily_trades = defaultdict(int)
    for t in trades:
        d = t["exit_dt"].date() if hasattr(t["exit_dt"], "date") else t["exit_dt"]
        daily_pnl[d] += t["pnl_net"]
        daily_trades[d] += 1

    sorted_dates = sorted(daily_pnl.keys())
    if len(sorted_dates) < 30:
        return {"found": False, "reason": f"Only {len(sorted_dates)} trading days"}

    best_window = None
    best_pnl = -float("inf")
    passing_windows = []

    for i in range(len(sorted_dates) - 29):
        window_dates = sorted_dates[i:i + 30]
        window_pnl = sum(daily_pnl[d] for d in window_dates)
        window_trades_count = sum(daily_trades[d] for d in window_dates)

        balance = APEX_ACCOUNT_SIZE
        peak = APEX_ACCOUNT_SIZE
        threshold = APEX_ACCOUNT_SIZE - APEX_MAX_TRAILING_DD
        blown = False
        worst_cushion = APEX_MAX_TRAILING_DD

        for d in window_dates:
            balance += daily_pnl[d]
            if balance > peak:
                peak = balance
                threshold = peak - APEX_MAX_TRAILING_DD
            cushion = balance - threshold
            worst_cushion = min(worst_cushion, cushion)
            if balance <= threshold:
                blown = True
                break

        passed_target = window_pnl >= APEX_PROFIT_TARGET
        if not blown and passed_target:
            passing_windows.append({
                "start": window_dates[0], "end": window_dates[-1],
                "pnl": window_pnl, "trades": window_trades_count,
                "worst_cushion": worst_cushion,
            })

        if not blown and window_pnl > best_pnl:
            best_pnl = window_pnl
            best_window = {
                "start": window_dates[0], "end": window_dates[-1],
                "pnl": window_pnl, "trades": window_trades_count,
                "worst_cushion": worst_cushion,
                "passed_target": passed_target,
            }

    return {
        "found": best_window is not None,
        "best_window": best_window,
        "passing_windows": len(passing_windows),
        "total_windows": len(sorted_dates) - 29,
    }


def analyze_config(trades, label, qty, rr, direction):
    """Full analysis of a config."""
    if not trades:
        return {"label": label, "total_trades": 0, "viable": False}

    winners = [t for t in trades if t["pnl_net"] > 0]
    losers = [t for t in trades if t["pnl_net"] <= 0]
    total_pnl = sum(t["pnl_net"] for t in trades)
    gross_wins = sum(t["pnl_net"] for t in winners)
    gross_losses = abs(sum(t["pnl_net"] for t in losers))

    trade_dates = set()
    for t in trades:
        d = t["exit_dt"].date() if hasattr(t["exit_dt"], "date") else t["exit_dt"]
        trade_dates.add(d)
    trading_days = len(trade_dates)

    return {
        "label": label, "qty": qty, "rr": rr, "direction": direction,
        "total_trades": len(trades),
        "winners": len(winners), "losers": len(losers),
        "win_rate": len(winners) / len(trades) * 100,
        "total_pnl": total_pnl,
        "profit_factor": gross_wins / gross_losses if gross_losses > 0 else float("inf"),
        "avg_per_trade": total_pnl / len(trades),
        "avg_per_day": total_pnl / trading_days if trading_days > 0 else 0,
        "trading_days": trading_days,
        "apex": simulate_apex_eod_dd(trades),
        "windows": find_best_30day_window(trades),
        "viable": not simulate_apex_eod_dd(trades)["blown"],
    }


def filter_trades_by_direction(trades, direction):
    return [t for t in trades if t["direction"] == direction]


def run_session_suite(sess_start: str, sess_end: str, session_label: str):
    """Run all configs for a given Nikkei session window."""
    print(f"\n{'#' * 100}")
    print(f"NIKKEI SESSION: {session_label} ({sess_start}-{sess_end} ET)")
    print(f"{'#' * 100}")

    bt_a = run_single_config(qty=1, rr_ratio=2.0, label="A",
                             sess_start=sess_start, sess_end=sess_end)
    bt_b = run_single_config(qty=2, rr_ratio=2.0, label="B",
                             sess_start=sess_start, sess_end=sess_end)
    bt_c = run_single_config(qty=2, rr_ratio=3.0, label="C",
                             sess_start=sess_start, sess_end=sess_end)
    bt_f = run_single_config(qty=3, rr_ratio=2.0, label="F",
                             sess_start=sess_start, sess_end=sess_end)

    configs = [
        ("A", bt_a["trades"], 1, 2.0, "both"),
        ("B", bt_b["trades"], 2, 2.0, "both"),
        ("C", bt_c["trades"], 2, 3.0, "both"),
        ("D", filter_trades_by_direction(bt_b["trades"], "short"), 2, 2.0, "short"),
        ("E", filter_trades_by_direction(bt_c["trades"], "short"), 2, 3.0, "short"),
        ("F", bt_f["trades"], 3, 2.0, "both"),
    ]

    results = []
    for label, trades, qty, rr, direction in configs:
        r = analyze_config(trades, label, qty, rr, direction)
        results.append(r)

    # Print results
    print(f"\n{'=' * 110}")
    print(f"APEX EVAL CONFIG COMPARISON — Nikkei (NKD) — {session_label}")
    print(f"{'=' * 110}")

    header = (
        f"{'Config':<8} {'Qty':>3} {'RR':>4} {'Dir':<6} "
        f"{'Trades':>6} {'WR%':>5} {'PF':>5} {'Total P&L':>10} "
        f"{'$/Trade':>8} {'$/Day':>7} {'Apex?':>6} {'Cushion':>8} "
        f"{'30d Pass':>8}"
    )
    print("\n" + header)
    print("-" * len(header))

    for r in results:
        if r["total_trades"] == 0:
            print(f"{r['label']:<8} {r.get('qty',0):>3} {r.get('rr',0):>4.1f} {r.get('direction',''):>6}   NO TRADES")
            continue
        apex_status = "SURV" if r["viable"] else "BLOWN"
        cushion = f"${r['apex']['worst_cushion']:,.0f}" if r["viable"] else "N/A"
        pw = r["windows"].get("passing_windows", 0)
        tw = r["windows"].get("total_windows", 0)
        ps = f"{pw}/{tw}" if pw > 0 else "0"

        print(
            f"{r['label']:<8} {r['qty']:>3} {r['rr']:>4.1f} {r['direction']:<6} "
            f"{r['total_trades']:>6} {r['win_rate']:>4.1f}% {r['profit_factor']:>5.2f} "
            f"${r['total_pnl']:>+9,.2f} "
            f"${r['avg_per_trade']:>+7,.2f} ${r['avg_per_day']:>+6,.0f} "
            f"{apex_status:>6} {cushion:>8} {ps:>8}"
        )

    # Verdict
    passing = [r for r in results if r.get("windows", {}).get("passing_windows", 0) > 0]
    viable = [r for r in results if r.get("viable")]

    if passing:
        best = max(passing, key=lambda r: r["windows"]["passing_windows"])
        print(f"\nBEST: {best['label']} — {best['windows']['passing_windows']} passing windows, "
              f"${best['avg_per_day']:+,.0f}/day")
    elif viable:
        best = max(viable, key=lambda r: r["total_pnl"])
        print(f"\nNo 30-day pass, but {len(viable)} survive DD. "
              f"Best: {best['label']} with ${best['total_pnl']:+,.2f}")
    else:
        print("\nNo config survives Apex trailing DD for this session.")

    return results


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # Test the Tokyo sessions identified by volatility analysis
    sessions = [
        ("1800", "2100", "Tokyo Morning 3h (18:00-21:00)"),
        ("1800", "2200", "Tokyo Morning 4h (18:00-22:00)"),
        ("1900", "2200", "Tokyo Core 3h (19:00-22:00)"),
        ("1900", "0100", "Tokyo Full 6h (19:00-01:00)"),
    ]

    all_results = {}
    for s_start, s_end, label in sessions:
        all_results[label] = run_session_suite(s_start, s_end, label)

    # Cross-session comparison
    print(f"\n\n{'=' * 110}")
    print("CROSS-SESSION COMPARISON (Nikkei)")
    print(f"{'=' * 110}")

    for cfg in ["A", "B", "C", "D", "E", "F"]:
        print(f"\n--- Config {cfg} ---")
        header = f"  {'Session':<40} {'Trades':>6} {'WR%':>6} {'PF':>5} {'Total P&L':>10} {'$/Trade':>8} {'Apex?':>6} {'30d Pass':>8}"
        print(header)
        for sess_label, results in all_results.items():
            r = next((x for x in results if x["label"] == cfg), None)
            if r is None or r["total_trades"] == 0:
                print(f"  {sess_label:<40} {'N/A':>6}")
                continue
            apex_s = "SURV" if r["viable"] else "BLOWN"
            pw = r["windows"].get("passing_windows", 0)
            tw = r["windows"].get("total_windows", 0)
            ps = f"{pw}/{tw}" if pw > 0 else "0"
            print(
                f"  {sess_label:<40} {r['total_trades']:>6} {r['win_rate']:>5.1f}% "
                f"{r['profit_factor']:>5.2f} ${r['total_pnl']:>+9,.2f} "
                f"${r['avg_per_trade']:>+7,.2f} {apex_s:>6} {ps:>8}"
            )


if __name__ == "__main__":
    main()
