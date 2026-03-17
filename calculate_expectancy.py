"""
Expectancy Calculator — Mabe-Style Metrics (PRD §4.2)

Computes:
  - Profit Factor
  - Win Rate
  - Expectancy per trade
  - Time-Stop Efficiency (how often the time stop was the exit vs SL/TP)
  - Average R-multiple

Input: Trade log CSV or JSON from backtester output.

Usage:
    python calculate_expectancy.py backtest_results/gap_backtest_AAPL_20250315.json
    python calculate_expectancy.py trades.csv
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)


def load_trades(filepath: str | Path) -> pd.DataFrame:
    """
    Load trade log from JSON (backtest report) or CSV.

    Expected columns: pnl, duration_hours, entry_price, exit_price, direction
    """
    filepath = Path(filepath)

    if filepath.suffix == ".json":
        with open(filepath) as f:
            data = json.load(f)

        # If it's a backtest report, extract the trades list
        if "trades" in data and isinstance(data["trades"], dict):
            # Summary-only report — compute from summary stats
            return pd.DataFrame([data["trades"]])
        elif "trade_log" in data:
            return pd.DataFrame(data["trade_log"])
        else:
            return pd.DataFrame([data])

    elif filepath.suffix == ".csv":
        return pd.read_csv(filepath)

    else:
        raise ValueError(f"Unsupported file format: {filepath.suffix}")


def compute_expectancy(trades: pd.DataFrame) -> dict:
    """
    Compute Mabe-style expectancy metrics from a trade log.

    Args:
        trades: DataFrame with at minimum a 'pnl' column.
                Optional: 'duration_hours', 'exit_type', 'risk' (for R-multiples).

    Returns:
        Dictionary of expectancy metrics.
    """
    if trades.empty:
        return {"error": "No trades to analyze"}

    # Handle summary-format input (single row with totals)
    if "total" in trades.columns and len(trades) == 1:
        row = trades.iloc[0]
        return {
            "total_trades": int(row.get("total", 0)),
            "winners": int(row.get("winners", 0)),
            "losers": int(row.get("losers", 0)),
            "win_rate_pct": float(row.get("win_rate", 0)),
            "profit_factor": float(row.get("profit_factor", 0)),
            "avg_pnl": float(row.get("avg_pnl", 0)),
            "note": "Computed from summary stats (no individual trade data)",
        }

    pnl = trades["pnl"]
    winners = pnl[pnl > 0]
    losers = pnl[pnl < 0]
    scratches = pnl[pnl == 0]

    total_trades = len(pnl)
    n_winners = len(winners)
    n_losers = len(losers)
    n_scratches = len(scratches)

    win_rate = n_winners / total_trades if total_trades > 0 else 0
    loss_rate = n_losers / total_trades if total_trades > 0 else 0

    avg_win = winners.mean() if n_winners > 0 else 0
    avg_loss = abs(losers.mean()) if n_losers > 0 else 0

    gross_profit = winners.sum() if n_winners > 0 else 0
    gross_loss = abs(losers.sum()) if n_losers > 0 else 0

    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")

    # Expectancy = (Win% * AvgWin) - (Loss% * AvgLoss)
    expectancy = (win_rate * avg_win) - (loss_rate * avg_loss)

    # Payoff ratio (reward-to-risk)
    payoff_ratio = avg_win / avg_loss if avg_loss > 0 else float("inf")

    result = {
        "total_trades": total_trades,
        "winners": n_winners,
        "losers": n_losers,
        "scratches": n_scratches,
        "win_rate_pct": round(win_rate * 100, 1),
        "loss_rate_pct": round(loss_rate * 100, 1),
        "avg_winner": round(avg_win, 2),
        "avg_loser": round(-abs(avg_loss), 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(-abs(gross_loss), 2),
        "net_profit": round(gross_profit - gross_loss, 2),
        "profit_factor": round(profit_factor, 2),
        "expectancy_per_trade": round(expectancy, 2),
        "payoff_ratio": round(payoff_ratio, 2),
    }

    # R-multiples (if risk data available)
    if "risk" in trades.columns:
        r_multiples = pnl / trades["risk"].abs()
        result["avg_r_multiple"] = round(r_multiples.mean(), 2)
        result["max_r_winner"] = round(r_multiples.max(), 2)
        result["max_r_loser"] = round(r_multiples.min(), 2)

    # Time-stop efficiency (if exit_type available)
    if "exit_type" in trades.columns:
        exit_types = trades["exit_type"].value_counts()
        total = exit_types.sum()
        result["exit_breakdown"] = {
            k: {"count": int(v), "pct": round(v / total * 100, 1)}
            for k, v in exit_types.items()
        }
        # Time stop efficiency = % of trades exited by time stop
        time_exits = exit_types.get("time_stop", 0) + exit_types.get("session_end", 0)
        result["time_stop_pct"] = round(time_exits / total * 100, 1)

    # Duration stats (if available)
    if "duration_hours" in trades.columns:
        durations = trades["duration_hours"]
        result["avg_duration_hours"] = round(durations.mean(), 1)
        result["avg_winner_duration"] = round(
            trades.loc[pnl > 0, "duration_hours"].mean(), 1
        ) if n_winners > 0 else 0
        result["avg_loser_duration"] = round(
            trades.loc[pnl < 0, "duration_hours"].mean(), 1
        ) if n_losers > 0 else 0

    return result


def print_expectancy_rich(metrics: dict, filepath: str):
    """Display expectancy metrics using rich."""
    try:
        from rich.console import Console
        from rich.table import Table
        from rich.panel import Panel
    except ImportError:
        print_expectancy_plain(metrics, filepath)
        return

    console = Console()

    console.print(Panel(
        f"[bold]Mabe Expectancy Report[/bold]  |  Source: {filepath}",
        style="blue",
    ))

    if "error" in metrics:
        console.print(f"[red]{metrics['error']}[/red]")
        return

    # Main metrics table
    table = Table(show_header=True, header_style="bold cyan", title="Trade Metrics")
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")

    pf_style = "green" if metrics.get("profit_factor", 0) > 1 else "red"
    wr_style = "green" if metrics.get("win_rate_pct", 0) > 50 else "yellow"
    exp_style = "green" if metrics.get("expectancy_per_trade", 0) > 0 else "red"

    table.add_row("Total Trades", str(metrics["total_trades"]))
    table.add_row("Winners / Losers",
                  f"{metrics['winners']} / {metrics['losers']}")
    table.add_row("Win Rate",
                  f"[{wr_style}]{metrics['win_rate_pct']}%[/{wr_style}]")
    table.add_row("Avg Winner", f"${metrics.get('avg_winner', 0):,.2f}")
    table.add_row("Avg Loser", f"${metrics.get('avg_loser', 0):,.2f}")
    table.add_row("Profit Factor",
                  f"[{pf_style}]{metrics['profit_factor']}[/{pf_style}]")
    table.add_row("Expectancy/Trade",
                  f"[{exp_style}]${metrics['expectancy_per_trade']:,.2f}[/{exp_style}]")
    table.add_row("Payoff Ratio", f"{metrics.get('payoff_ratio', 0):.2f}")
    table.add_row("Net Profit", f"${metrics.get('net_profit', 0):,.2f}")

    if "avg_r_multiple" in metrics:
        table.add_row("Avg R-Multiple", f"{metrics['avg_r_multiple']:.2f}R")

    if "avg_duration_hours" in metrics:
        table.add_row("Avg Duration", f"{metrics['avg_duration_hours']}h")

    if "time_stop_pct" in metrics:
        table.add_row("Time Stop Exits", f"{metrics['time_stop_pct']}%")

    console.print(table)

    # Exit breakdown
    if "exit_breakdown" in metrics:
        exit_table = Table(title="Exit Type Breakdown", header_style="bold cyan")
        exit_table.add_column("Exit Type", style="bold")
        exit_table.add_column("Count", justify="right")
        exit_table.add_column("% of Total", justify="right")

        for exit_type, data in metrics["exit_breakdown"].items():
            exit_table.add_row(exit_type, str(data["count"]), f"{data['pct']}%")

        console.print(exit_table)


def print_expectancy_plain(metrics: dict, filepath: str):
    """Fallback plain-text output."""
    print(f"\n{'='*50}")
    print(f"  Mabe Expectancy Report")
    print(f"  Source: {filepath}")
    print(f"{'='*50}")

    if "error" in metrics:
        print(f"  Error: {metrics['error']}")
        return

    print(f"  Total Trades:      {metrics['total_trades']}")
    print(f"  Winners/Losers:    {metrics['winners']}/{metrics['losers']}")
    print(f"  Win Rate:          {metrics['win_rate_pct']}%")
    print(f"  Avg Winner:        ${metrics.get('avg_winner', 0):,.2f}")
    print(f"  Avg Loser:         ${metrics.get('avg_loser', 0):,.2f}")
    print(f"  Profit Factor:     {metrics['profit_factor']}")
    print(f"  Expectancy/Trade:  ${metrics['expectancy_per_trade']:,.2f}")
    print(f"  Payoff Ratio:      {metrics.get('payoff_ratio', 0):.2f}")
    print(f"  Net Profit:        ${metrics.get('net_profit', 0):,.2f}")

    if "avg_r_multiple" in metrics:
        print(f"  Avg R-Multiple:    {metrics['avg_r_multiple']:.2f}R")
    if "avg_duration_hours" in metrics:
        print(f"  Avg Duration:      {metrics['avg_duration_hours']}h")
    if "time_stop_pct" in metrics:
        print(f"  Time Stop Exits:   {metrics['time_stop_pct']}%")
    print()


def main():
    parser = argparse.ArgumentParser(description="Mabe Expectancy Calculator")
    parser.add_argument("filepath", help="Path to trade log (JSON or CSV)")
    parser.add_argument("--json", action="store_true",
                        help="Output raw JSON instead of formatted table")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    trades = load_trades(args.filepath)
    metrics = compute_expectancy(trades)

    if args.json:
        print(json.dumps(metrics, indent=2, default=str))
    else:
        print_expectancy_rich(metrics, args.filepath)


if __name__ == "__main__":
    main()
