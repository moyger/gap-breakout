"""
Trend Catcher — Apex Eval Configuration Comparison
Runs 6 configs (A-F) varying contracts, RR ratio, and direction filter.
Simulates Apex EOD trailing DD and time-to-pass for each.

Configs:
  A: 1 contract, RR 2:1, both directions (baseline)
  B: 2 contracts, RR 2:1, both directions
  C: 2 contracts, RR 3:1, both directions
  D: 2 contracts, RR 2:1, short only
  E: 2 contracts, RR 3:1, short only
  F: 3 contracts, RR 2:1, both directions
"""

import logging
from collections import defaultdict
from datetime import date

import backtrader as bt
import yaml

from backtest.strategy import TrendCatcherStrategy
from backtest.feeds import create_feeds
from backtest.commission import configure_mnq_costs
from backtest.analyzers import PropFirmAnalyzer, TradeDurationAnalyzer

logger = logging.getLogger(__name__)

# Apex Trader Funding constants
APEX_ACCOUNT_SIZE = 50_000.0
APEX_MAX_TRAILING_DD = 2_500.0
APEX_PROFIT_TARGET = 3_000.0


def load_config():
    with open("config/strategy.yaml") as f:
        return yaml.safe_load(f)


def run_single_config(qty: int, rr_ratio: float, label: str,
                      sess_start: str | None = None,
                      sess_end: str | None = None) -> dict:
    """Run a single backtest with given qty and rr_ratio, return trades + metrics."""
    config = load_config()
    tc = config["trend_catcher"]
    filters = config["filters"]
    entry = config["entry"]
    risk = config["risk"]
    instrument = config["instrument"]

    # Allow session override
    s_start = sess_start or filters["session_start"]
    s_end = sess_end or filters["session_end"]

    cerebro = bt.Cerebro()
    cerebro.broker.setcash(APEX_ACCOUNT_SIZE)
    configure_mnq_costs(cerebro)
    cerebro.broker.set_coc(True)

    cache_dir = config.get("data", {}).get("cache_dir", "data/cache")
    data_1h, data_5min = create_feeds(cache_dir=cache_dir)
    cerebro.adddata(data_1h)
    cerebro.adddata(data_5min)

    cerebro.addstrategy(
        TrendCatcherStrategy,
        tc_len=tc["atr_length"],
        tc_mult=tc["atr_multiplier"],
        tc_smooth=tc["smoothing_period"],
        use_vwap=filters["vwap_enabled"],
        use_sess=filters["session_enabled"],
        sess_start=s_start,
        sess_end=s_end,
        sess_tz=filters.get("session_tz", "America/New_York"),
        max_wait=entry["max_wait_bars"],
        sl_mode=risk["sl_mode"],
        sl_atr_mult=risk["sl_atr_mult"],
        sl_fixed=risk["sl_fixed_dollars"],
        rr_ratio=rr_ratio,
        use_trail=risk["trail_after_1r"],
        point_value=instrument["point_value"],
        qty=qty,
    )

    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")

    logger.info(f"Running config {label}: qty={qty}, rr={rr_ratio}")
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


def filter_trades_by_direction(trades: list, direction: str) -> list:
    """Keep only trades matching the given direction."""
    return [t for t in trades if t["direction"] == direction]


def simulate_apex_eod_dd(trades: list) -> dict:
    """
    Simulate Apex EOD trailing drawdown.
    Returns detailed day-by-day simulation.
    """
    if not trades:
        return {
            "blown": True,
            "worst_cushion": 0,
            "days_to_pass": None,
            "final_balance": APEX_ACCOUNT_SIZE,
            "peak_balance": APEX_ACCOUNT_SIZE,
            "daily_log": [],
        }

    # Group trades by date
    daily_pnl = defaultdict(float)
    for t in trades:
        trade_date = t["exit_dt"].date() if hasattr(t["exit_dt"], "date") else t["exit_dt"]
        daily_pnl[trade_date] += t["pnl_net"]

    sorted_dates = sorted(daily_pnl.keys())

    balance = APEX_ACCOUNT_SIZE
    peak_balance = APEX_ACCOUNT_SIZE
    threshold = APEX_ACCOUNT_SIZE - APEX_MAX_TRAILING_DD  # $47,500
    blown = False
    blown_date = None
    passed = False
    pass_date = None
    worst_cushion = APEX_MAX_TRAILING_DD
    daily_log = []

    for d in sorted_dates:
        pnl = daily_pnl[d]
        balance += pnl

        # EOD: update peak and threshold
        if balance > peak_balance:
            peak_balance = balance
            threshold = peak_balance - APEX_MAX_TRAILING_DD

        cushion = balance - threshold

        daily_log.append({
            "date": d,
            "pnl": pnl,
            "balance": balance,
            "peak": peak_balance,
            "threshold": threshold,
            "cushion": cushion,
        })

        if cushion < worst_cushion:
            worst_cushion = cushion

        # Check blown
        if balance <= threshold and not blown:
            blown = True
            blown_date = d
            break  # Account is blown, stop

        # Check passed (profit target)
        if not passed and (balance - APEX_ACCOUNT_SIZE) >= APEX_PROFIT_TARGET:
            passed = True
            pass_date = d

    # Count trading days
    days_to_pass = None
    if passed and pass_date:
        days_to_pass = sorted_dates.index(pass_date) + 1

    return {
        "blown": blown,
        "blown_date": blown_date,
        "passed": passed,
        "pass_date": pass_date,
        "days_to_pass": days_to_pass,
        "worst_cushion": worst_cushion,
        "final_balance": balance,
        "peak_balance": peak_balance,
        "daily_log": daily_log,
    }


def find_best_30day_window(trades: list) -> dict:
    """
    Find the best rolling 30-trading-day window.
    Returns the window that maximizes P&L while surviving Apex DD.
    """
    if not trades:
        return {"found": False}

    # Group trades by date
    daily_pnl = defaultdict(float)
    daily_trades = defaultdict(int)
    for t in trades:
        trade_date = t["exit_dt"].date() if hasattr(t["exit_dt"], "date") else t["exit_dt"]
        daily_pnl[trade_date] += t["pnl_net"]
        daily_trades[trade_date] += 1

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

        # Simulate Apex DD within this window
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
                "start": window_dates[0],
                "end": window_dates[-1],
                "pnl": window_pnl,
                "trades": window_trades_count,
                "worst_cushion": worst_cushion,
            })

        if not blown and window_pnl > best_pnl:
            best_pnl = window_pnl
            best_window = {
                "start": window_dates[0],
                "end": window_dates[-1],
                "pnl": window_pnl,
                "trades": window_trades_count,
                "worst_cushion": worst_cushion,
                "passed_target": passed_target,
            }

    return {
        "found": best_window is not None,
        "best_window": best_window,
        "passing_windows": len(passing_windows),
        "total_windows": len(sorted_dates) - 29,
    }


def analyze_config(trades: list, label: str, qty: int, rr: float, direction: str) -> dict:
    """Full analysis of a config: metrics + Apex sim + 30-day windows."""
    if not trades:
        return {"label": label, "total_trades": 0, "viable": False}

    winners = [t for t in trades if t["pnl_net"] > 0]
    losers = [t for t in trades if t["pnl_net"] <= 0]
    total_pnl = sum(t["pnl_net"] for t in trades)
    gross_wins = sum(t["pnl_net"] for t in winners)
    gross_losses = abs(sum(t["pnl_net"] for t in losers))

    # Trading days
    trade_dates = set()
    for t in trades:
        d = t["exit_dt"].date() if hasattr(t["exit_dt"], "date") else t["exit_dt"]
        trade_dates.add(d)
    trading_days = len(trade_dates)

    avg_per_day = total_pnl / trading_days if trading_days > 0 else 0
    avg_per_trade = total_pnl / len(trades) if trades else 0

    apex_sim = simulate_apex_eod_dd(trades)
    window_analysis = find_best_30day_window(trades)

    return {
        "label": label,
        "qty": qty,
        "rr": rr,
        "direction": direction,
        "total_trades": len(trades),
        "winners": len(winners),
        "losers": len(losers),
        "win_rate": len(winners) / len(trades) * 100,
        "total_pnl": total_pnl,
        "profit_factor": gross_wins / gross_losses if gross_losses > 0 else float("inf"),
        "avg_per_trade": avg_per_trade,
        "avg_per_day": avg_per_day,
        "trading_days": trading_days,
        "apex": apex_sim,
        "windows": window_analysis,
        "viable": not apex_sim["blown"],
    }


def print_results(results: list):
    """Print comparison table."""
    print("\n" + "=" * 100)
    print("APEX EVAL CONFIG COMPARISON — Trend Catcher MNQ")
    print("=" * 100)

    # Summary table
    header = (
        f"{'Config':<8} {'Qty':>3} {'RR':>4} {'Dir':<6} "
        f"{'Trades':>6} {'WR%':>5} {'PF':>5} {'Total P&L':>10} "
        f"{'$/Trade':>8} {'$/Day':>7} {'Apex?':>6} {'Cushion':>8} "
        f"{'30d Pass':>8}"
    )
    print("\n" + header)
    print("-" * len(header))

    for r in results:
        apex_status = "SURV" if r["viable"] else "BLOWN"
        cushion = f"${r['apex']['worst_cushion']:,.0f}" if r["viable"] else "N/A"
        pass_windows = r["windows"].get("passing_windows", 0)
        total_windows = r["windows"].get("total_windows", 0)

        if pass_windows > 0:
            pass_str = f"{pass_windows}/{total_windows}"
        else:
            pass_str = "0"

        print(
            f"{r['label']:<8} {r['qty']:>3} {r['rr']:>4.1f} {r['direction']:<6} "
            f"{r['total_trades']:>6} {r['win_rate']:>4.1f}% {r['profit_factor']:>5.2f} "
            f"${r['total_pnl']:>+9,.2f} "
            f"${r['avg_per_trade']:>+7,.2f} ${r['avg_per_day']:>+6,.0f} "
            f"{apex_status:>6} {cushion:>8} {pass_str:>8}"
        )

    # Detailed analysis for each config
    print("\n" + "=" * 100)
    print("DETAILED ANALYSIS")
    print("=" * 100)

    for r in results:
        print(f"\n--- Config {r['label']}: {r['qty']} contracts, RR {r['rr']:.0f}:1, {r['direction']} ---")
        print(f"  Trades: {r['total_trades']} ({r['winners']}W / {r['losers']}L)")
        print(f"  Win Rate: {r['win_rate']:.1f}%")
        print(f"  Profit Factor: {r['profit_factor']:.2f}")
        print(f"  Total P&L: ${r['total_pnl']:+,.2f}")
        print(f"  Avg/Trade: ${r['avg_per_trade']:+,.2f}")
        print(f"  Avg/Day: ${r['avg_per_day']:+,.0f}")
        print(f"  Trading Days: {r['trading_days']}")

        apex = r["apex"]
        print(f"  Apex Survived: {'YES' if r['viable'] else 'NO'}")
        if r["viable"]:
            print(f"  Apex Worst Cushion: ${apex['worst_cushion']:,.2f}")
            if apex["passed"]:
                print(f"  Apex Target Hit: YES on {apex['pass_date']} ({apex['days_to_pass']} trading days)")
            else:
                print(f"  Apex Target Hit: NO (need ${APEX_PROFIT_TARGET - (apex['final_balance'] - APEX_ACCOUNT_SIZE):,.0f} more)")
        else:
            print(f"  Blown on: {apex['blown_date']}")

        w = r["windows"]
        if w.get("found"):
            print(f"  Best 30-Day Window: ${w['best_window']['pnl']:+,.2f} "
                  f"({w['best_window']['start']} to {w['best_window']['end']}, "
                  f"{w['best_window']['trades']} trades)")
            print(f"  Windows Passing $3K Target: {w.get('passing_windows', 0)} / {w.get('total_windows', 0)}")
        else:
            reason = w.get("reason", "No surviving windows")
            print(f"  Best 30-Day Window: None ({reason})")

    # Verdict
    print("\n" + "=" * 100)
    print("VERDICT")
    print("=" * 100)

    viable = [r for r in results if r["viable"]]
    passing = [r for r in results if r["windows"].get("passing_windows", 0) > 0]

    if passing:
        best = max(passing, key=lambda r: r["windows"]["passing_windows"])
        print(f"\nBEST CONFIG: {best['label']} — "
              f"{best['windows']['passing_windows']} passing 30-day windows, "
              f"${best['avg_per_day']:+,.0f}/day avg")
        print(f"  Settings: {best['qty']} contracts, RR {best['rr']:.0f}:1, {best['direction']}")
    elif viable:
        best = max(viable, key=lambda r: r["total_pnl"])
        print(f"\nNo config passes $3K in 30 days, but {len(viable)} survive Apex DD.")
        print(f"Best survivor: {best['label']} with ${best['total_pnl']:+,.2f} total P&L")
    else:
        print("\nNo config survives Apex trailing DD. Strategy needs fundamental changes.")


def run_session_suite(sess_start: str, sess_end: str, session_label: str):
    """Run all 6 configs for a given session window."""
    print(f"\n{'#' * 100}")
    print(f"SESSION: {session_label} ({sess_start}-{sess_end} ET)")
    print(f"{'#' * 100}")
    print(f"Running 4 backtests (unique qty/rr combos)...")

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

    print(f"\nAnalyzing all 6 configurations...")
    results = []
    for label, trades, qty, rr, direction in configs:
        r = analyze_config(trades, label, qty, rr, direction)
        results.append(r)

    print_results(results)
    return results


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # Test multiple session windows
    sessions = [
        ("0830", "1600", "Original (08:30-16:00)"),
        ("0900", "1200", "Tight Volatile (09:00-12:00)"),
        ("0900", "1300", "Extended Morning (09:00-13:00)"),
    ]

    all_results = {}
    for s_start, s_end, label in sessions:
        all_results[label] = run_session_suite(s_start, s_end, label)

    # Cross-session comparison
    print("\n\n" + "=" * 100)
    print("CROSS-SESSION COMPARISON (same config across sessions)")
    print("=" * 100)

    config_labels = ["A", "B", "C", "D", "E", "F"]
    for cfg in config_labels:
        print(f"\n--- Config {cfg} ---")
        header = f"  {'Session':<30} {'Trades':>6} {'WR%':>6} {'PF':>5} {'Total P&L':>10} {'$/Trade':>8} {'Apex?':>6} {'30d Pass':>8}"
        print(header)
        for sess_label, results in all_results.items():
            r = next((x for x in results if x["label"] == cfg), None)
            if r is None or r["total_trades"] == 0:
                print(f"  {sess_label:<30} {'N/A':>6}")
                continue
            apex_s = "SURV" if r["viable"] else "BLOWN"
            pw = r["windows"].get("passing_windows", 0)
            tw = r["windows"].get("total_windows", 0)
            ps = f"{pw}/{tw}" if pw > 0 else "0"
            print(
                f"  {sess_label:<30} {r['total_trades']:>6} {r['win_rate']:>5.1f}% "
                f"{r['profit_factor']:>5.2f} ${r['total_pnl']:>+9,.2f} "
                f"${r['avg_per_trade']:>+7,.2f} {apex_s:>6} {ps:>8}"
            )


if __name__ == "__main__":
    main()
