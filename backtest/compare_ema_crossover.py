"""
EMA Crossover 9/21 — Configuration Comparison

Runs the EMA crossover strategy across multiple configurations:
- Trade sizes: 0.5, 1.0, 2.0 ETH
- Leverage: 1x, 2x, 3x, 5x, 10x
- Session filter: on (US hours only) vs off (24/7)

Then compares results against the Trend Catcher strategy.
"""

import json
import logging
import sys
from datetime import datetime
from itertools import product
from pathlib import Path

from backtest.run_ema_crossover import run_ema_crossover_backtest

# Configuration matrix
QUANTITIES = [0.5, 1.0, 2.0]
LEVERAGES = [1, 2, 3, 5, 10]
SESSION_MODES = [True, False]

INITIAL_CAPITAL = 2500.0
START_DATE = "2023-03-07"
END_DATE = "2026-03-07"


def run_comparison():
    results = []
    total = len(QUANTITIES) * len(LEVERAGES) * len(SESSION_MODES)
    i = 0

    for qty, leverage, use_session in product(QUANTITIES, LEVERAGES, SESSION_MODES):
        i += 1
        session_label = "session" if use_session else "24/7"
        label = f"qty={qty} lev={leverage}x {session_label}"
        print(f"\n[{i}/{total}] Running: {label}")

        try:
            report = run_ema_crossover_backtest(
                initial_capital=INITIAL_CAPITAL,
                leverage=leverage,
                qty_override=qty,
                session_override=use_session,
                start_date=START_DATE,
                end_date=END_DATE,
            )

            results.append({
                "qty": qty,
                "leverage": leverage,
                "session_filter": use_session,
                "label": label,
                "trades": report["trades"]["total"],
                "win_rate": report["trades"]["win_rate"],
                "profit_factor": report["trades"]["profit_factor"],
                "total_pnl": report["performance"]["total_pnl"],
                "total_return_pct": report["performance"]["total_return_pct"],
                "max_dd_pct": report["performance"]["max_drawdown_pct"],
                "max_dd_dollars": report["performance"]["max_drawdown_dollars"],
                "sharpe": report["performance"]["sharpe_ratio"],
                "avg_pnl": report["trades"]["avg_pnl"],
                "avg_duration_h": report["duration"]["avg_hours"],
                "final_equity": report["performance"]["final_equity"],
            })

        except Exception as e:
            print(f"  ERROR: {e}")
            results.append({
                "qty": qty,
                "leverage": leverage,
                "session_filter": use_session,
                "label": label,
                "trades": 0,
                "error": str(e),
            })

    return results


def print_comparison_table(results):
    valid = [r for r in results if r.get("trades", 0) > 0]
    errored = [r for r in results if r.get("trades", 0) == 0]

    if errored:
        print("\n" + "=" * 80)
        print("  CONFIGURATIONS WITH ERRORS")
        print("=" * 80)
        for r in errored:
            print(f"  {r['label']}: {r.get('error', 'no trades')}")

    # Table 1: Session filter comparison at 5x leverage
    print("\n" + "=" * 100)
    print("  TABLE 1: SESSION FILTER IMPACT (5x leverage) — EMA 9/21")
    print("=" * 100)
    print(f"  {'Qty':>5} {'Session':>8} {'Trades':>7} {'WR%':>6} {'PF':>6} {'PnL':>10} {'Ret%':>8} {'MaxDD%':>8} {'Sharpe':>8}")
    print("-" * 100)

    for qty in QUANTITIES:
        for sess in SESSION_MODES:
            r = next((x for x in valid if x["qty"] == qty and x["leverage"] == 5 and x["session_filter"] == sess), None)
            if r:
                sess_str = "US" if sess else "24/7"
                sharpe_str = f"{r['sharpe']:.2f}" if r['sharpe'] else "N/A"
                print(f"  {r['qty']:>5.1f} {sess_str:>8} {r['trades']:>7} {r['win_rate']:>5.1f}% {r['profit_factor']:>5.2f} "
                      f"${r['total_pnl']:>9,.2f} {r['total_return_pct']:>7.1f}% {r['max_dd_pct']:>7.1f}% {sharpe_str:>8}")
        print()

    # Table 2: Leverage comparison
    for sess in SESSION_MODES:
        sess_label = "US Session Only" if sess else "24/7 (No Session Filter)"
        print("\n" + "=" * 110)
        print(f"  TABLE 2{'a' if sess else 'b'}: LEVERAGE COMPARISON — {sess_label} — EMA 9/21")
        print(f"  Capital: ${INITIAL_CAPITAL:,.0f}")
        print("=" * 110)
        print(f"  {'Qty':>5} {'Lev':>5} {'Trades':>7} {'WR%':>6} {'PF':>6} {'PnL':>10} {'Ret%':>8} "
              f"{'MaxDD$':>9} {'MaxDD%':>8} {'Sharpe':>8} {'$/Trade':>9}")
        print("-" * 110)

        for qty in QUANTITIES:
            for lev in LEVERAGES:
                r = next((x for x in valid if x["qty"] == qty and x["leverage"] == lev and x["session_filter"] == sess), None)
                if r:
                    sharpe_str = f"{r['sharpe']:.2f}" if r['sharpe'] else "N/A"
                    print(f"  {r['qty']:>5.1f} {r['leverage']:>4}x {r['trades']:>7} {r['win_rate']:>5.1f}% {r['profit_factor']:>5.2f} "
                          f"${r['total_pnl']:>9,.2f} {r['total_return_pct']:>7.1f}% "
                          f"${r['max_dd_dollars']:>8,.2f} {r['max_dd_pct']:>7.1f}% {sharpe_str:>8} "
                          f"${r['avg_pnl']:>8,.2f}")
            print()

    # Table 3: Risk analysis
    print("\n" + "=" * 100)
    print("  TABLE 3: RISK ANALYSIS — Can $2,500 Capital Survive?")
    print("=" * 100)
    print(f"  {'Config':>25} {'MaxDD$':>9} {'DD/Capital':>11} {'Survives?':>10} {'Final$':>9}")
    print("-" * 100)

    for r in sorted(valid, key=lambda x: x.get("max_dd_dollars", 0)):
        dd_pct_of_capital = (r["max_dd_dollars"] / INITIAL_CAPITAL) * 100
        survives = "YES" if dd_pct_of_capital <= 50 else "RISKY" if dd_pct_of_capital <= 100 else "NO"
        print(f"  {r['label']:>25} ${r['max_dd_dollars']:>8,.2f} {dd_pct_of_capital:>9.1f}% {survives:>10} ${r['final_equity']:>8,.2f}")

    # Top 5
    profitable = [r for r in valid if r["total_pnl"] > 0]
    if profitable:
        print("\n" + "=" * 100)
        print("  TOP 5 CONFIGURATIONS BY RISK-ADJUSTED RETURN — EMA 9/21")
        print("=" * 100)

        for r in profitable:
            dd = r["max_dd_pct"] if r["max_dd_pct"] > 0 else 0.01
            r["risk_adj"] = r["total_return_pct"] / dd

        top5 = sorted(profitable, key=lambda x: x["risk_adj"], reverse=True)[:5]
        for rank, r in enumerate(top5, 1):
            sess_str = "US-session" if r["session_filter"] else "24/7"
            print(f"  #{rank}: qty={r['qty']} lev={r['leverage']}x {sess_str}")
            print(f"      Return: {r['total_return_pct']:.1f}% | PnL: ${r['total_pnl']:,.2f} | "
                  f"MaxDD: {r['max_dd_pct']:.1f}% (${r['max_dd_dollars']:,.2f}) | "
                  f"PF: {r['profit_factor']:.2f} | Trades: {r['trades']}")
            print()

    # Strategy comparison: load Trend Catcher results
    print_strategy_comparison(valid)


def print_strategy_comparison(ema_results):
    """Compare EMA crossover against Trend Catcher results."""
    # Find most recent Trend Catcher comparison
    results_dir = Path("backtest_results")
    tc_files = sorted(results_dir.glob("eth_config_comparison_*.json"))
    if not tc_files:
        print("\n  (No Trend Catcher comparison results found for side-by-side)")
        return

    with open(tc_files[-1]) as f:
        tc_data = json.load(f)
    tc_results = tc_data["results"]

    # Compare best configs at 5x leverage with session filter
    print("\n" + "=" * 120)
    print("  STRATEGY COMPARISON: EMA 9/21 vs TREND CATCHER (5x leverage, US session)")
    print("=" * 120)
    print(f"  {'Qty':>5} {'Strategy':>15} {'Trades':>7} {'WR%':>6} {'PF':>6} {'PnL':>10} {'Ret%':>8} "
          f"{'MaxDD$':>9} {'MaxDD%':>8} {'$/Trade':>9} {'AvgDur':>7}")
    print("-" * 120)

    for qty in QUANTITIES:
        ema = next((x for x in ema_results if x["qty"] == qty and x["leverage"] == 5 and x["session_filter"]), None)
        tc = next((x for x in tc_results if x.get("qty") == qty and x.get("leverage") == 5 and x.get("session_filter")), None)

        if ema:
            sharpe_str = f"{ema['sharpe']:.2f}" if ema.get('sharpe') else "N/A"
            dur_str = f"{ema.get('avg_duration_h', 0):.1f}h"
            print(f"  {qty:>5.1f} {'EMA 9/21':>15} {ema['trades']:>7} {ema['win_rate']:>5.1f}% {ema['profit_factor']:>5.2f} "
                  f"${ema['total_pnl']:>9,.2f} {ema['total_return_pct']:>7.1f}% "
                  f"${ema['max_dd_dollars']:>8,.2f} {ema['max_dd_pct']:>7.1f}% "
                  f"${ema['avg_pnl']:>8,.2f} {dur_str:>7}")

        if tc and "error" not in tc:
            dur_str = f"{tc.get('avg_duration_h', 0):.1f}h"
            print(f"  {qty:>5.1f} {'Trend Catcher':>15} {tc['trades']:>7} {tc['win_rate']:>5.1f}% {tc['profit_factor']:>5.2f} "
                  f"${tc['total_pnl']:>9,.2f} {tc['total_return_pct']:>7.1f}% "
                  f"${tc['max_dd_dollars']:>8,.2f} {tc['max_dd_pct']:>7.1f}% "
                  f"${tc['avg_pnl']:>8,.2f} {dur_str:>7}")

        print()

    # Compare best of each strategy (across all configs)
    ema_profitable = [r for r in ema_results if r.get("total_pnl", 0) > 0]
    tc_profitable = [r for r in tc_results if r.get("total_pnl", 0) > 0 and "error" not in r]

    print("  BEST OF EACH STRATEGY:")
    if ema_profitable:
        best_ema = max(ema_profitable, key=lambda x: x["total_return_pct"])
        sess_str = "US-session" if best_ema["session_filter"] else "24/7"
        print(f"    EMA 9/21:       qty={best_ema['qty']} lev={best_ema['leverage']}x {sess_str} → "
              f"{best_ema['total_return_pct']:.1f}% | PF {best_ema['profit_factor']:.2f} | {best_ema['trades']} trades")
    else:
        print(f"    EMA 9/21:       No profitable configurations")

    if tc_profitable:
        best_tc = max(tc_profitable, key=lambda x: x["total_return_pct"])
        sess_str = "US-session" if best_tc["session_filter"] else "24/7"
        print(f"    Trend Catcher:  qty={best_tc['qty']} lev={best_tc['leverage']}x {sess_str} → "
              f"{best_tc['total_return_pct']:.1f}% | PF {best_tc['profit_factor']:.2f} | {best_tc['trades']} trades")
    print()


def save_results(results, output_dir="backtest_results"):
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out / f"ema_crossover_comparison_{ts}.json"
    with open(path, "w") as f:
        json.dump({
            "run_timestamp": datetime.now().isoformat(),
            "strategy": "EMA Crossover 9/21",
            "initial_capital": INITIAL_CAPITAL,
            "date_range": f"{START_DATE} to {END_DATE}",
            "results": results,
        }, f, indent=2, default=str)
    print(f"\nResults saved to {path}")
    return path


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )

    print("=" * 100)
    print("  ETHUSDT EMA CROSSOVER 9/21 — Configuration Comparison")
    print(f"  Capital: ${INITIAL_CAPITAL:,.0f} | Period: {START_DATE} -> {END_DATE}")
    print(f"  Quantities: {QUANTITIES} ETH | Leverage: {LEVERAGES}x | Session: on/off")
    print("=" * 100)

    results = run_comparison()
    print_comparison_table(results)
    save_results(results)
