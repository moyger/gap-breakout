"""
Trend Catcher — MNQ Parameter Optimization for Apex Eval
Four-stage grid search: trend params → risk params → session tuning → walk-forward.

Objective: Maximize count of passing 30-day Apex eval windows.

Usage:
    .venv/bin/python -m backtest.optimize
"""

import csv
import itertools
import logging
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import backtrader as bt

from backtest.strategy import TrendCatcherStrategy
from backtest.feeds import create_feeds
from backtest.commission import configure_mnq_costs
from backtest.analyzers import TradeDurationAnalyzer
from backtest.compare_apex_configs import (
    APEX_ACCOUNT_SIZE,
    APEX_MAX_TRAILING_DD,
    APEX_PROFIT_TARGET,
    simulate_apex_eod_dd,
    find_best_30day_window,
)

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path("backtest_results/optimization")


def run_single_optimization(
    tc_len: int,
    tc_mult: float,
    tc_smooth: int,
    use_vwap: bool,
    use_trail: bool,
    sl_atr_mult: float,
    rr_ratio: float,
    max_wait: int,
    qty: int,
    sess_start: str,
    sess_end: str,
    cache_dir: str = "data/cache",
    start_date: str | None = None,
    end_date: str | None = None,
    initial_capital: float = 50_000.0,
) -> dict:
    """
    Run one fully parameterized backtest (no YAML dependency).
    Returns params + trade metrics + Apex eval results.
    """
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_capital)
    configure_mnq_costs(cerebro)
    cerebro.broker.set_coc(True)

    data_1h, data_5min = create_feeds(
        cache_dir=cache_dir,
        start_date=start_date,
        end_date=end_date,
    )
    cerebro.adddata(data_1h)
    cerebro.adddata(data_5min)

    cerebro.addstrategy(
        TrendCatcherStrategy,
        tc_len=tc_len,
        tc_mult=tc_mult,
        tc_smooth=tc_smooth,
        use_vwap=use_vwap,
        use_sess=True,
        sess_start=sess_start,
        sess_end=sess_end,
        sess_tz="America/New_York",
        max_wait=max_wait,
        sl_mode="ATR",
        sl_atr_mult=sl_atr_mult,
        sl_fixed=200.0,
        rr_ratio=rr_ratio,
        use_trail=use_trail,
        point_value=2.0,
        qty=qty,
    )

    cerebro.addanalyzer(TradeDurationAnalyzer, _name="duration")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")

    results = cerebro.run()
    strat = results[0]

    duration = strat.analyzers.duration.get_analysis()
    drawdown = strat.analyzers.drawdown.get_analysis()
    trades = duration.get("trades", [])
    final_equity = cerebro.broker.getvalue()
    total_pnl = final_equity - initial_capital

    # Compute trade metrics
    winners = [t for t in trades if t["pnl_net"] > 0]
    losers = [t for t in trades if t["pnl_net"] <= 0]
    gross_wins = sum(t["pnl_net"] for t in winners)
    gross_losses = abs(sum(t["pnl_net"] for t in losers))
    win_rate = len(winners) / len(trades) * 100 if trades else 0
    pf = gross_wins / gross_losses if gross_losses > 0 else float("inf")
    avg_trade = total_pnl / len(trades) if trades else 0

    # Apex evaluation
    window_analysis = find_best_30day_window(trades)
    apex_windows = window_analysis.get("passing_windows", 0)
    total_windows = window_analysis.get("total_windows", 0)

    params = {
        "tc_len": tc_len,
        "tc_mult": tc_mult,
        "tc_smooth": tc_smooth,
        "use_vwap": use_vwap,
        "use_trail": use_trail,
        "sl_atr_mult": sl_atr_mult,
        "rr_ratio": rr_ratio,
        "max_wait": max_wait,
        "qty": qty,
        "sess_start": sess_start,
        "sess_end": sess_end,
    }

    return {
        **params,
        "total_trades": len(trades),
        "winners": len(winners),
        "losers": len(losers),
        "win_rate": round(win_rate, 1),
        "profit_factor": round(pf, 2),
        "total_pnl": round(total_pnl, 2),
        "avg_trade": round(avg_trade, 2),
        "max_dd": round(drawdown.get("max", {}).get("moneydown", 0), 2),
        "apex_windows": apex_windows,
        "total_windows": total_windows,
        "apex_pass_rate": round(apex_windows / total_windows * 100, 1) if total_windows > 0 else 0,
        "trades_raw": trades,  # Keep for walk-forward
    }


def save_results(results: list[dict], filename: str):
    """Save results to CSV (excluding raw trades)."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    filepath = OUTPUT_DIR / filename

    if not results:
        logger.warning(f"No results to save for {filename}")
        return

    # Exclude trades_raw from CSV
    keys = [k for k in results[0].keys() if k != "trades_raw"]

    with open(filepath, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)

    logger.info(f"Saved {len(results)} results to {filepath}")


def print_top_results(results: list[dict], n: int = 10, title: str = ""):
    """Print top N results sorted by apex_windows."""
    sorted_results = sorted(results, key=lambda r: (r["apex_windows"], r["profit_factor"]), reverse=True)
    top = sorted_results[:n]

    print(f"\n{'=' * 120}")
    print(f"TOP {n} — {title}")
    print(f"{'=' * 120}")

    header = (
        f"{'#':>3} {'tc_len':>6} {'tc_mult':>7} {'smooth':>6} {'VWAP':>5} "
        f"{'SL_ATR':>6} {'RR':>4} {'Wait':>4} {'Qty':>3} {'Sess':>11} "
        f"{'Trades':>6} {'WR%':>5} {'PF':>5} {'Total P&L':>10} {'$/Trade':>8} "
        f"{'Apex Win':>8} {'Pass%':>6}"
    )
    print(header)
    print("-" * 120)

    for i, r in enumerate(top, 1):
        sess = f"{r['sess_start']}-{r['sess_end']}"
        print(
            f"{i:>3} {r['tc_len']:>6} {r['tc_mult']:>7.2f} {r['tc_smooth']:>6} "
            f"{'Y' if r['use_vwap'] else 'N':>5} "
            f"{r['sl_atr_mult']:>6.1f} {r['rr_ratio']:>4.1f} {r['max_wait']:>4} {r['qty']:>3} "
            f"{sess:>11} "
            f"{r['total_trades']:>6} {r['win_rate']:>4.1f}% {r['profit_factor']:>5.2f} "
            f"${r['total_pnl']:>+9,.2f} ${r['avg_trade']:>+7,.2f} "
            f"{r['apex_windows']:>8} {r['apex_pass_rate']:>5.1f}%"
        )

    return sorted_results


def run_stage1():
    """Stage 1: Trend detection parameter sweep."""
    print("\n" + "#" * 120)
    print("STAGE 1: TREND DETECTION SWEEP")
    print("#" * 120)

    # Grid
    tc_lens = [10, 12, 14, 16, 20]
    tc_mults = [0.75, 1.0, 1.25, 1.5]
    tc_smooths = [3, 5, 7, 10]

    # Fixed risk params (current best = Config C)
    fixed = dict(
        use_vwap=True, use_trail=False,
        sl_atr_mult=2.5, rr_ratio=3.0, max_wait=10,
        qty=2, sess_start="0900", sess_end="1300",
    )

    combos = list(itertools.product(tc_lens, tc_mults, tc_smooths))
    total = len(combos)
    results = []

    print(f"Running {total} trend param combinations...")
    t0 = time.time()

    for i, (tc_len, tc_mult, tc_smooth) in enumerate(combos, 1):
        if i % 10 == 0 or i == 1:
            elapsed = time.time() - t0
            eta = elapsed / i * (total - i) if i > 0 else 0
            print(f"  [{i}/{total}] tc_len={tc_len}, tc_mult={tc_mult}, tc_smooth={tc_smooth} "
                  f"(elapsed: {elapsed:.0f}s, ETA: {eta:.0f}s)")

        r = run_single_optimization(
            tc_len=tc_len, tc_mult=tc_mult, tc_smooth=tc_smooth, **fixed
        )
        results.append(r)

    elapsed = time.time() - t0
    print(f"\nStage 1 complete: {total} runs in {elapsed:.0f}s ({elapsed/total:.1f}s/run)")

    # Test top-5 with VWAP off
    sorted_res = sorted(results, key=lambda r: (r["apex_windows"], r["profit_factor"]), reverse=True)
    top5_trend = sorted_res[:5]

    print(f"\nTesting top-5 trend combos with VWAP disabled...")
    for r in top5_trend:
        r_novwap = run_single_optimization(
            tc_len=r["tc_len"], tc_mult=r["tc_mult"], tc_smooth=r["tc_smooth"],
            use_vwap=False, use_trail=False,
            sl_atr_mult=2.5, rr_ratio=3.0, max_wait=10,
            qty=2, sess_start="0900", sess_end="1300",
        )
        results.append(r_novwap)

    save_results(results, "stage1_trend_sweep.csv")
    sorted_all = print_top_results(results, n=10, title="Stage 1 — Trend Detection")

    # Return top-3 unique trend param sets
    seen = set()
    top3 = []
    for r in sorted_all:
        key = (r["tc_len"], r["tc_mult"], r["tc_smooth"], r["use_vwap"])
        if key not in seen:
            seen.add(key)
            top3.append({
                "tc_len": r["tc_len"],
                "tc_mult": r["tc_mult"],
                "tc_smooth": r["tc_smooth"],
                "use_vwap": r["use_vwap"],
            })
            if len(top3) >= 3:
                break

    print(f"\nTop-3 trend combos advancing to Stage 2:")
    for i, t in enumerate(top3, 1):
        print(f"  {i}. tc_len={t['tc_len']}, tc_mult={t['tc_mult']}, "
              f"tc_smooth={t['tc_smooth']}, VWAP={'Y' if t['use_vwap'] else 'N'}")

    return top3, results


def run_stage2(top_trend_combos: list):
    """Stage 2: Risk parameter sweep for top trend combos."""
    print("\n" + "#" * 120)
    print("STAGE 2: RISK PARAMETER SWEEP")
    print("#" * 120)

    sl_atr_mults = [1.5, 2.0, 2.5, 3.0]
    rr_ratios = [2.0, 2.5, 3.0, 3.5, 4.0]
    max_waits = [5, 7, 10]

    risk_combos = list(itertools.product(sl_atr_mults, rr_ratios, max_waits))
    total = len(top_trend_combos) * len(risk_combos)
    results = []

    print(f"Running {total} risk param combinations ({len(top_trend_combos)} trend × {len(risk_combos)} risk)...")
    t0 = time.time()
    count = 0

    for trend in top_trend_combos:
        for sl_atr, rr, mw in risk_combos:
            count += 1
            if count % 20 == 0 or count == 1:
                elapsed = time.time() - t0
                eta = elapsed / count * (total - count) if count > 0 else 0
                print(f"  [{count}/{total}] sl_atr={sl_atr}, rr={rr}, max_wait={mw} "
                      f"(elapsed: {elapsed:.0f}s, ETA: {eta:.0f}s)")

            r = run_single_optimization(
                tc_len=trend["tc_len"],
                tc_mult=trend["tc_mult"],
                tc_smooth=trend["tc_smooth"],
                use_vwap=trend["use_vwap"],
                use_trail=False,
                sl_atr_mult=sl_atr,
                rr_ratio=rr,
                max_wait=mw,
                qty=2,
                sess_start="0900",
                sess_end="1300",
            )
            results.append(r)

    elapsed = time.time() - t0
    print(f"\nStage 2 complete: {total} runs in {elapsed:.0f}s ({elapsed/total:.1f}s/run)")

    save_results(results, "stage2_risk_sweep.csv")
    sorted_all = print_top_results(results, n=10, title="Stage 2 — Risk Parameters")

    # Return top-5 unique configs
    seen = set()
    top5 = []
    for r in sorted_all:
        key = (r["tc_len"], r["tc_mult"], r["tc_smooth"], r["use_vwap"],
               r["sl_atr_mult"], r["rr_ratio"], r["max_wait"])
        if key not in seen:
            seen.add(key)
            top5.append({
                "tc_len": r["tc_len"], "tc_mult": r["tc_mult"],
                "tc_smooth": r["tc_smooth"], "use_vwap": r["use_vwap"],
                "sl_atr_mult": r["sl_atr_mult"], "rr_ratio": r["rr_ratio"],
                "max_wait": r["max_wait"],
            })
            if len(top5) >= 5:
                break

    print(f"\nTop-5 configs advancing to Stage 3:")
    for i, c in enumerate(top5, 1):
        print(f"  {i}. tc_len={c['tc_len']}, tc_mult={c['tc_mult']}, "
              f"tc_smooth={c['tc_smooth']}, VWAP={'Y' if c['use_vwap'] else 'N'}, "
              f"sl_atr={c['sl_atr_mult']}, rr={c['rr_ratio']}, wait={c['max_wait']}")

    return top5, results


def run_stage3(top_configs: list):
    """Stage 3: Session window fine-tuning."""
    print("\n" + "#" * 120)
    print("STAGE 3: SESSION WINDOW TUNING")
    print("#" * 120)

    sessions = [
        ("0930", "1200"),
        ("0900", "1300"),
        ("0830", "1400"),
    ]

    total = len(top_configs) * len(sessions)
    results = []

    print(f"Running {total} session combinations ({len(top_configs)} configs × {len(sessions)} sessions)...")
    t0 = time.time()
    count = 0

    for cfg in top_configs:
        for sess_start, sess_end in sessions:
            count += 1
            print(f"  [{count}/{total}] {sess_start}-{sess_end} with tc_len={cfg['tc_len']}, "
                  f"tc_mult={cfg['tc_mult']}, rr={cfg['rr_ratio']}")

            r = run_single_optimization(
                tc_len=cfg["tc_len"],
                tc_mult=cfg["tc_mult"],
                tc_smooth=cfg["tc_smooth"],
                use_vwap=cfg["use_vwap"],
                use_trail=False,
                sl_atr_mult=cfg["sl_atr_mult"],
                rr_ratio=cfg["rr_ratio"],
                max_wait=cfg["max_wait"],
                qty=2,
                sess_start=sess_start,
                sess_end=sess_end,
            )
            results.append(r)

    elapsed = time.time() - t0
    print(f"\nStage 3 complete: {total} runs in {elapsed:.0f}s")

    save_results(results, "stage3_session_tuning.csv")
    sorted_all = print_top_results(results, n=10, title="Stage 3 — Session Tuning")

    # Return top-5
    top5 = sorted_all[:5]
    return top5, results


def run_walk_forward(top_configs: list):
    """Stage 4: Walk-forward validation (IS vs OOS)."""
    print("\n" + "#" * 120)
    print("STAGE 4: WALK-FORWARD VALIDATION")
    print("#" * 120)
    print("IS period: 2025-01-01 to 2025-09-30")
    print("OOS period: 2025-10-01 to 2026-02-28")

    results = []

    for i, cfg in enumerate(top_configs, 1):
        label = (f"tc_len={cfg['tc_len']}, tc_mult={cfg['tc_mult']}, "
                 f"tc_smooth={cfg['tc_smooth']}, sl_atr={cfg['sl_atr_mult']}, "
                 f"rr={cfg['rr_ratio']}, wait={cfg['max_wait']}, "
                 f"sess={cfg['sess_start']}-{cfg['sess_end']}")
        print(f"\n  [{i}/{len(top_configs)}] {label}")

        common = dict(
            tc_len=cfg["tc_len"], tc_mult=cfg["tc_mult"],
            tc_smooth=cfg["tc_smooth"], use_vwap=cfg["use_vwap"],
            use_trail=False, sl_atr_mult=cfg["sl_atr_mult"],
            rr_ratio=cfg["rr_ratio"], max_wait=cfg["max_wait"],
            qty=2, sess_start=cfg["sess_start"], sess_end=cfg["sess_end"],
        )

        # In-sample
        is_result = run_single_optimization(
            **common, start_date="2025-01-01", end_date="2025-09-30",
        )

        # Out-of-sample
        oos_result = run_single_optimization(
            **common, start_date="2025-10-01", end_date="2026-02-28",
        )

        # Full period (already computed in stage 3, recompute for consistency)
        full_result = run_single_optimization(**common)

        # Compute walk-forward efficiency
        is_windows = is_result["apex_windows"]
        oos_windows = oos_result["apex_windows"]
        is_total = is_result["total_windows"]
        oos_total = oos_result["total_windows"]

        is_rate = is_windows / is_total * 100 if is_total > 0 else 0
        oos_rate = oos_windows / oos_total * 100 if oos_total > 0 else 0
        wfe = oos_rate / is_rate if is_rate > 0 else 0

        overfit_flag = "OVERFIT" if wfe < 0.5 and is_rate > 10 else "OK"

        row = {
            **{k: v for k, v in cfg.items()},
            "is_trades": is_result["total_trades"],
            "is_pf": is_result["profit_factor"],
            "is_wr": is_result["win_rate"],
            "is_pnl": is_result["total_pnl"],
            "is_apex_windows": is_windows,
            "is_total_windows": is_total,
            "is_pass_rate": round(is_rate, 1),
            "oos_trades": oos_result["total_trades"],
            "oos_pf": oos_result["profit_factor"],
            "oos_wr": oos_result["win_rate"],
            "oos_pnl": oos_result["total_pnl"],
            "oos_apex_windows": oos_windows,
            "oos_total_windows": oos_total,
            "oos_pass_rate": round(oos_rate, 1),
            "full_apex_windows": full_result["apex_windows"],
            "full_pass_rate": full_result["apex_pass_rate"],
            "wfe": round(wfe, 2),
            "verdict": overfit_flag,
        }
        results.append(row)

        print(f"    IS:  {is_windows}/{is_total} windows ({is_rate:.1f}%), "
              f"PF={is_result['profit_factor']:.2f}, {is_result['total_trades']} trades")
        print(f"    OOS: {oos_windows}/{oos_total} windows ({oos_rate:.1f}%), "
              f"PF={oos_result['profit_factor']:.2f}, {oos_result['total_trades']} trades")
        print(f"    WFE: {wfe:.2f} — {overfit_flag}")

    save_results(results, "stage4_walk_forward.csv")

    # Print summary
    print(f"\n{'=' * 120}")
    print("WALK-FORWARD SUMMARY")
    print(f"{'=' * 120}")

    header = (
        f"{'#':>3} {'tc_len':>6} {'mult':>5} {'smooth':>6} {'SL':>4} {'RR':>4} "
        f"{'Sess':>11} {'IS Win':>7} {'IS%':>5} {'OOS Win':>8} {'OOS%':>5} "
        f"{'WFE':>5} {'Verdict':>8}"
    )
    print(header)
    print("-" * 100)

    for i, r in enumerate(results, 1):
        sess = f"{r['sess_start']}-{r['sess_end']}"
        print(
            f"{i:>3} {r['tc_len']:>6} {r['tc_mult']:>5.2f} {r['tc_smooth']:>6} "
            f"{r['sl_atr_mult']:>4.1f} {r['rr_ratio']:>4.1f} {sess:>11} "
            f"{r['is_apex_windows']:>3}/{r['is_total_windows']:<3} {r['is_pass_rate']:>4.1f}% "
            f"{r['oos_apex_windows']:>4}/{r['oos_total_windows']:<3} {r['oos_pass_rate']:>4.1f}% "
            f"{r['wfe']:>5.2f} {r['verdict']:>8}"
        )

    return results


def main():
    """Run the full 4-stage optimization pipeline."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    t_start = time.time()
    print("=" * 120)
    print("MNQ TREND CATCHER — PARAMETER OPTIMIZATION")
    print(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Objective: Maximize Apex 30-day eval pass windows")
    print(f"Baseline: Config C (tc_len=14, tc_mult=1.0, tc_smooth=5, "
          f"sl_atr=2.5, rr=3.0, wait=10, sess=0900-1300) → 29 passing windows")
    print("=" * 120)

    # Stage 1: Trend detection sweep
    top3_trend, s1_results = run_stage1()

    # Stage 2: Risk parameter sweep
    top5_risk, s2_results = run_stage2(top3_trend)

    # Stage 3: Session tuning
    top5_final, s3_results = run_stage3(top5_risk)

    # Stage 4: Walk-forward validation
    # Build config dicts for walk-forward from top5_final results
    wf_configs = []
    for r in top5_final:
        wf_configs.append({
            "tc_len": r["tc_len"], "tc_mult": r["tc_mult"],
            "tc_smooth": r["tc_smooth"], "use_vwap": r["use_vwap"],
            "sl_atr_mult": r["sl_atr_mult"], "rr_ratio": r["rr_ratio"],
            "max_wait": r["max_wait"],
            "sess_start": r["sess_start"], "sess_end": r["sess_end"],
        })
    wf_results = run_walk_forward(wf_configs)

    # Final verdict
    elapsed = time.time() - t_start
    total_runs = len(s1_results) + len(s2_results) + len(s3_results) + len(wf_configs) * 3

    print(f"\n{'=' * 120}")
    print("FINAL VERDICT")
    print(f"{'=' * 120}")
    print(f"Total backtests: {total_runs} in {elapsed:.0f}s ({elapsed/60:.1f} min)")

    # Find best non-overfit config
    valid = [r for r in wf_results if r["verdict"] == "OK"]
    if valid:
        best = max(valid, key=lambda r: r["full_apex_windows"])
        print(f"\nBEST CONFIG (walk-forward validated):")
        print(f"  tc_len={best['tc_len']}, tc_mult={best['tc_mult']}, tc_smooth={best['tc_smooth']}")
        print(f"  sl_atr_mult={best['sl_atr_mult']}, rr_ratio={best['rr_ratio']}, max_wait={best['max_wait']}")
        print(f"  Session: {best['sess_start']}-{best['sess_end']}")
        print(f"  Full period: {best['full_apex_windows']} Apex passing windows ({best['full_pass_rate']}%)")
        print(f"  IS: {best['is_apex_windows']} windows ({best['is_pass_rate']}%)")
        print(f"  OOS: {best['oos_apex_windows']} windows ({best['oos_pass_rate']}%)")
        print(f"  WFE: {best['wfe']:.2f}")

        improvement = best['full_apex_windows'] - 29
        if improvement > 0:
            print(f"\n  Improvement over baseline: +{improvement} windows "
                  f"({29} → {best['full_apex_windows']})")
        elif improvement == 0:
            print(f"\n  No improvement over baseline (29 windows). Current config is already near-optimal.")
        else:
            print(f"\n  Baseline (29 windows) still best. Current config is robust.")
    else:
        print("\nAll top configs flagged as OVERFIT. Baseline Config C remains recommended.")
        print("Consider expanding the dataset or reducing parameter granularity.")


if __name__ == "__main__":
    main()
