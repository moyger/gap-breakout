"""
Gap Scanner — Daily Workflow (PRD §5.1)

Scans the universe for stocks meeting Mabe criteria:
  - Gap >= 3.5% from prior close
  - RVOL >= 2.0
  - Price > $5

Output: Rich CLI table of Top N gap candidates.

Usage:
    python get_gap_candidates.py                    # Today's scan, S&P 500
    python get_gap_candidates.py --date 2025-03-10  # Specific date
    python get_gap_candidates.py --universe nasdaq100
    python get_gap_candidates.py --gap 5.0          # Custom gap threshold
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime

import pandas as pd
import yaml

from data.fetch_equity import fetch_daily, get_sp500_tickers, get_nasdaq100_tickers
from engine.gap import scan_universe

logger = logging.getLogger(__name__)


def load_config(config_path: str = "config/gap_breakout.yaml") -> dict:
    with open(config_path) as f:
        return yaml.safe_load(f)


def get_universe(universe: str) -> list[str]:
    """Resolve universe name to list of tickers."""
    if universe == "sp500":
        return get_sp500_tickers()
    elif universe == "nasdaq100":
        return get_nasdaq100_tickers()
    else:
        # Assume comma-separated list
        return [t.strip().upper() for t in universe.split(",")]


def print_results_rich(candidates: pd.DataFrame, scan_date: str, config: dict):
    """Display results using rich tables."""
    try:
        from rich.console import Console
        from rich.table import Table
        from rich.panel import Panel
    except ImportError:
        # Fallback to plain text
        print_results_plain(candidates, scan_date, config)
        return

    console = Console()

    # Header
    gap_thresh = config["gap_filter"]["gap_threshold_pct"]
    rvol_thresh = config["gap_filter"]["rvol_threshold"]
    console.print(Panel(
        f"[bold]Mabe Gap Scanner[/bold]  |  Date: {scan_date}  |  "
        f"Gap >= {gap_thresh}%  |  RVOL >= {rvol_thresh}",
        style="blue",
    ))

    if candidates.empty:
        console.print("[yellow]No gap candidates found matching criteria.[/yellow]")
        return

    # Build table
    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("#", style="dim", width=3)
    table.add_column("Ticker", style="bold")
    table.add_column("Direction", justify="center")
    table.add_column("Gap %", justify="right")
    table.add_column("RVOL", justify="right")
    table.add_column("Prev Close", justify="right")
    table.add_column("Open", justify="right")
    table.add_column("Volume", justify="right")

    for i, row in candidates.iterrows():
        direction_style = "green" if row["direction"] == "UP" else "red"
        table.add_row(
            str(i + 1),
            row["ticker"],
            f"[{direction_style}]{row['direction']}[/{direction_style}]",
            f"{row['gap_pct']:+.2f}%",
            f"{row['rvol']:.1f}x",
            f"${row['prev_close']:.2f}",
            f"${row['open']:.2f}",
            f"{row['volume']:,.0f}",
        )

    console.print(table)
    console.print(f"\n[dim]Showing top {len(candidates)} candidates[/dim]")


def print_results_plain(candidates: pd.DataFrame, scan_date: str, config: dict):
    """Fallback plain-text output."""
    gap_thresh = config["gap_filter"]["gap_threshold_pct"]
    rvol_thresh = config["gap_filter"]["rvol_threshold"]

    print(f"\n{'='*60}")
    print(f"  Mabe Gap Scanner  |  {scan_date}")
    print(f"  Gap >= {gap_thresh}%  |  RVOL >= {rvol_thresh}")
    print(f"{'='*60}")

    if candidates.empty:
        print("  No gap candidates found matching criteria.")
        return

    print(f"\n  {'#':<3} {'Ticker':<8} {'Dir':<5} {'Gap%':>8} {'RVOL':>6} "
          f"{'PrevCl':>9} {'Open':>9} {'Volume':>12}")
    print(f"  {'-'*3} {'-'*8} {'-'*5} {'-'*8} {'-'*6} {'-'*9} {'-'*9} {'-'*12}")

    for i, row in candidates.iterrows():
        print(f"  {i+1:<3} {row['ticker']:<8} {row['direction']:<5} "
              f"{row['gap_pct']:>+7.2f}% {row['rvol']:>5.1f}x "
              f"${row['prev_close']:>8.2f} ${row['open']:>8.2f} "
              f"{row['volume']:>11,.0f}")

    print(f"\n  Showing top {len(candidates)} candidates\n")


def main():
    parser = argparse.ArgumentParser(description="Mabe Gap Scanner")
    parser.add_argument("--date", type=str, default=None,
                        help="Scan date (YYYY-MM-DD), default=today")
    parser.add_argument("--universe", type=str, default=None,
                        help="Ticker universe: sp500, nasdaq100, or comma-separated list")
    parser.add_argument("--gap", type=float, default=None,
                        help="Override gap threshold %%")
    parser.add_argument("--rvol", type=float, default=None,
                        help="Override RVOL threshold")
    parser.add_argument("--top", type=int, default=None,
                        help="Number of top candidates")
    parser.add_argument("--config", type=str, default="config/gap_breakout.yaml",
                        help="Config file path")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    config = load_config(args.config)
    gap_cfg = config["gap_filter"]
    scanner_cfg = config["scanner"]

    # Apply overrides
    gap_threshold = args.gap or gap_cfg["gap_threshold_pct"]
    rvol_threshold = args.rvol or gap_cfg["rvol_threshold"]
    top_n = args.top or scanner_cfg["top_n"]
    universe_name = args.universe or scanner_cfg["universe"]
    scan_date = args.date or datetime.now().strftime("%Y-%m-%d")

    # Get tickers
    logger.info(f"Loading {universe_name} universe...")
    tickers = get_universe(universe_name)
    if not tickers:
        print("Error: Could not load ticker universe.")
        sys.exit(1)
    logger.info(f"Scanning {len(tickers)} tickers...")

    # Fetch daily data — need ~15 trading days for RVOL lookback
    lookback_start = (
        pd.Timestamp(scan_date) - pd.Timedelta(days=30)
    ).strftime("%Y-%m-%d")

    daily_data = {}
    for ticker in tickers:
        try:
            df = fetch_daily(ticker, lookback_start, scan_date,
                             cache_dir=config["data"]["cache_dir"])
            if not df.empty:
                daily_data[ticker] = df
        except Exception:
            continue

    logger.info(f"Fetched data for {len(daily_data)} tickers")

    # Scan
    candidates = scan_universe(
        tickers=list(daily_data.keys()),
        daily_data=daily_data,
        date=scan_date,
        gap_threshold_pct=gap_threshold,
        rvol_threshold=rvol_threshold,
        price_floor=gap_cfg["price_floor"],
        rvol_lookback=gap_cfg["rvol_lookback_days"],
        top_n=top_n,
    )

    # Display
    print_results_rich(candidates, scan_date, config)


if __name__ == "__main__":
    main()
