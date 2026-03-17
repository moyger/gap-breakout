"""
ETHUSDT Configuration Comparison — Qty × Leverage × Session Filter

Runs the Trend Catcher strategy across multiple configurations to compare:
- Trade sizes: 0.5, 1.0, 2.0 ETH
- Leverage: 1x, 2x, 3x, 5x, 10x
- Session filter: on (US hours only) vs off (24/7)

All runs use the same 3-year dataset and $2,500 starting capital.
"""

import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from itertools import product

from backtest.run_ethusd import run_ethusd_backtest

logger = logging.getLogger(__name__)

# Configuration matrix
QUANTITIES = [0.5, 1.0, 2.0]
LEVERAGES = [1, 2, 3, 5, 10]
SESSION_MODES = [True, False]  # True = US session only, False = 24/7

INITIAL_CAPITAL = 2500.0
START_DATE = "2023-03-07"
END_DATE = "2026-03-07"


def run_comparison():
    """Run all configuration combinations and collect results."""
    results = []
    total = len(QUANTITIES) * len(LEVERAGES) * len(SESSION_MODES)
    i = 0

    for qty, leverage, use_session in product(QUANTITIES, LEVERAGES, SESSION_MODES):
        i += 1
        session_label = "session" if use_session else "24/7"
        label = f"qty={qty} lev={leverage}x {session_label}"
        print(f"\n[{i}/{total}] Running: {label}")

        # Check if margin is sufficient for this qty + leverage combo
        # ETH ~$2,000-$4,000 range. At $4,000: margin = qty * 4000 / leverage
        # With $2,500 capital, need margin < capital
        # Worst case: 2 ETH * $4,000 / 1x = $8,000 > $2,500 — will get margin rejections

        try:
            report = run_ethusd_backtest(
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
    """Print formatted comparison tables."""

    # Filter out errored runs
    valid = [r for r in results if r.get("trades", 0) > 0]
    errored = [r for r in results if r.get("trades", 0) == 0]

    if errored:
        print("\n" + "=" * 80)
        print("  CONFIGURATIONS WITH ERRORS (likely margin insufficient)")
        print("=" * 80)
        for r in errored:
            print(f"  {r['label']}: {r.get('error', 'no trades')}")

    # ── Table 1: Session Filter Comparison (grouped by qty) ──
    print("\n" + "=" * 100)
    print("  TABLE 1: SESSION FILTER IMPACT (5x leverage)")
    print("  Compares US-session-only vs 24/7 trading")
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

    # ── Table 2: Leverage Comparison (grouped by qty, session=off for 24/7) ──
    for sess in SESSION_MODES:
        sess_label = "US Session Only" if sess else "24/7 (No Session Filter)"
        print("\n" + "=" * 110)
        print(f"  TABLE 2{'a' if sess else 'b'}: LEVERAGE COMPARISON — {sess_label}")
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

    # ── Table 3: Risk Analysis — DD as % of Capital ──
    print("\n" + "=" * 100)
    print("  TABLE 3: RISK ANALYSIS — Can $2,500 Capital Survive?")
    print("  Kill switch at 20% DD = $500 max drawdown")
    print("=" * 100)
    print(f"  {'Config':>25} {'MaxDD$':>9} {'DD/Capital':>11} {'Survives?':>10} {'Final$':>9}")
    print("-" * 100)

    for r in sorted(valid, key=lambda x: x.get("max_dd_dollars", 0)):
        dd_pct_of_capital = (r["max_dd_dollars"] / INITIAL_CAPITAL) * 100
        survives = "YES" if dd_pct_of_capital <= 50 else "RISKY" if dd_pct_of_capital <= 100 else "NO"
        print(f"  {r['label']:>25} ${r['max_dd_dollars']:>8,.2f} {dd_pct_of_capital:>9.1f}% {survives:>10} ${r['final_equity']:>8,.2f}")

    # ── Summary: Best configurations ──
    profitable = [r for r in valid if r["total_pnl"] > 0]
    if profitable:
        print("\n" + "=" * 100)
        print("  TOP 5 CONFIGURATIONS BY RISK-ADJUSTED RETURN")
        print("=" * 100)

        # Score: return / max_dd_pct (higher is better)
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


def save_results(results, output_dir="backtest_results"):
    """Save raw results to JSON."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out / f"eth_config_comparison_{ts}.json"
    with open(path, "w") as f:
        json.dump({
            "run_timestamp": datetime.now().isoformat(),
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
    print("  ETHUSDT TREND CATCHER — Configuration Comparison")
    print(f"  Capital: ${INITIAL_CAPITAL:,.0f} | Period: {START_DATE} → {END_DATE}")
    print(f"  Quantities: {QUANTITIES} ETH | Leverage: {LEVERAGES}x | Session: on/off")
    print("=" * 100)

    results = run_comparison()
    print_comparison_table(results)

    if "--save" in sys.argv:
        save_results(results)
    else:
        save_results(results)  # Always save for this comparison
