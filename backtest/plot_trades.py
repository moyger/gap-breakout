"""
Trend Catcher — Trade Visualization
Plots last N trades on 1H MNQ candlestick chart with VWAP overlay.
"""

import logging
from datetime import timedelta
from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.patches as mpatches
import numpy as np
import pandas as pd

from backtest.run import run_backtest
from data.fetch import load_data
from engine.indicators import compute_vwap

logger = logging.getLogger(__name__)

# Chart style
BULL_COLOR = "#26a69a"
BEAR_COLOR = "#ef5350"
VWAP_COLOR = "#42a5f5"
BG_COLOR = "#1e1e2e"
GRID_COLOR = "#2e2e3e"
TEXT_COLOR = "#cdd6f4"
LONG_ENTRY_COLOR = "#00e676"
SHORT_ENTRY_COLOR = "#ff1744"
WIN_COLOR = "#00e676"
LOSS_COLOR = "#ff1744"


def plot_last_trades(n_trades: int = 10, padding_bars: int = 12):
    """
    Run backtest, extract last N trades, and plot on 1H candlestick chart.

    Args:
        n_trades: Number of recent trades to show.
        padding_bars: Extra bars before/after trade window.
    """
    # Run backtest and get strategy object
    logger.info("Running backtest...")
    report, strat = run_backtest(return_strategy=True)

    # Extract trades from analyzer
    analysis = strat.analyzers.duration.get_analysis()
    all_trades = analysis.get("trades", [])

    if not all_trades:
        logger.error("No trades found in backtest results.")
        return

    trades = all_trades[-n_trades:]
    logger.info(f"Plotting last {len(trades)} trades")

    # Load 1H OHLCV data
    data = load_data()
    df = data["1h"].copy()

    # Compute VWAP on 1H bars
    vwap = compute_vwap(df["high"], df["low"], df["close"], df["volume"], df.index)

    # Determine chart window — localize naive trade datetimes to UTC
    # (Backtrader returns naive datetimes, DataFrame index is UTC-aware)
    first_entry = pd.Timestamp(min(t["entry_dt"] for t in trades), tz="UTC")
    last_exit = pd.Timestamp(max(t["exit_dt"] for t in trades), tz="UTC")

    # Add padding
    window_start = first_entry - timedelta(hours=padding_bars)
    window_end = last_exit + timedelta(hours=padding_bars)

    # Slice data to window
    mask = (df.index >= window_start) & (df.index <= window_end)
    df_window = df.loc[mask]
    vwap_window = vwap.loc[mask]

    if df_window.empty:
        logger.error("No data in chart window. Check trade timestamps vs data range.")
        return

    # Create figure
    fig, ax = plt.subplots(figsize=(20, 10))
    fig.patch.set_facecolor(BG_COLOR)
    ax.set_facecolor(BG_COLOR)

    # Draw candlesticks
    _draw_candlesticks(ax, df_window)

    # Draw VWAP
    ax.plot(df_window.index, vwap_window.values, color=VWAP_COLOR,
            linewidth=1.5, linestyle="--", alpha=0.8, label="VWAP")

    # Draw trades
    _draw_trades(ax, trades, df_window)

    # Formatting
    ax.set_title(f"MNQ 1H — Last {len(trades)} Trades", color=TEXT_COLOR,
                 fontsize=16, fontweight="bold", pad=15)
    ax.set_ylabel("Price", color=TEXT_COLOR, fontsize=12)

    ax.tick_params(colors=TEXT_COLOR, labelsize=9)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d %H:%M"))
    ax.xaxis.set_major_locator(mdates.AutoDateLocator())
    fig.autofmt_xdate(rotation=45)

    ax.grid(True, color=GRID_COLOR, alpha=0.5, linewidth=0.5)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["bottom"].set_color(GRID_COLOR)
    ax.spines["left"].set_color(GRID_COLOR)

    # Legend
    legend_handles = [
        mpatches.Patch(color=VWAP_COLOR, label="VWAP"),
        plt.Line2D([0], [0], marker="^", color="w", markerfacecolor=LONG_ENTRY_COLOR,
                   markersize=10, linestyle="None", label="Long Entry"),
        plt.Line2D([0], [0], marker="v", color="w", markerfacecolor=SHORT_ENTRY_COLOR,
                   markersize=10, linestyle="None", label="Short Entry"),
        plt.Line2D([0], [0], marker="X", color="w", markerfacecolor=WIN_COLOR,
                   markersize=10, linestyle="None", label="Win Exit"),
        plt.Line2D([0], [0], marker="X", color="w", markerfacecolor=LOSS_COLOR,
                   markersize=10, linestyle="None", label="Loss Exit"),
    ]
    ax.legend(handles=legend_handles, loc="upper left", fontsize=9,
              facecolor=BG_COLOR, edgecolor=GRID_COLOR, labelcolor=TEXT_COLOR)

    # Summary stats
    total_pnl = sum(t["pnl_net"] for t in trades)
    winners = sum(1 for t in trades if t["pnl_net"] > 0)
    summary = (f"Trades: {len(trades)}  |  W/L: {winners}/{len(trades) - winners}  |  "
               f"Net P&L: ${total_pnl:+,.2f}")
    ax.text(0.5, -0.12, summary, transform=ax.transAxes, fontsize=11,
            ha="center", color=TEXT_COLOR, fontweight="bold")

    plt.tight_layout()

    # Save
    output_dir = Path("backtest_results")
    output_dir.mkdir(exist_ok=True)
    output_path = output_dir / "last_10_trades.png"
    fig.savefig(output_path, dpi=150, bbox_inches="tight", facecolor=BG_COLOR)
    logger.info(f"Chart saved to {output_path}")

    plt.show()


def _draw_candlesticks(ax, df):
    """Draw OHLC candlesticks on the axes."""
    dates = mdates.date2num(df.index.to_pydatetime())

    # Calculate bar width (~60% of average spacing)
    if len(dates) > 1:
        avg_spacing = np.median(np.diff(dates))
        width = avg_spacing * 0.6
    else:
        width = 0.02

    for i in range(len(df)):
        o, h, l, c = df.iloc[i][["open", "high", "low", "close"]]
        date = dates[i]

        color = BULL_COLOR if c >= o else BEAR_COLOR

        # Body
        body_bottom = min(o, c)
        body_height = abs(c - o) if abs(c - o) > 0 else 0.25
        rect = mpatches.FancyBboxPatch(
            (date - width / 2, body_bottom), width, body_height,
            boxstyle="round,pad=0", facecolor=color, edgecolor=color,
            linewidth=0.5,
        )
        ax.add_patch(rect)

        # Wicks
        ax.plot([date, date], [l, body_bottom], color=color, linewidth=0.8)
        ax.plot([date, date], [min(o, c) + body_height, h], color=color, linewidth=0.8)

    ax.set_xlim(dates[0] - width * 2, dates[-1] + width * 2)
    ax.set_ylim(df["low"].min() - 20, df["high"].max() + 20)


def _draw_trades(ax, trades, df_window):
    """Draw trade entry/exit markers and connecting lines."""
    for i, trade in enumerate(trades):
        entry_dt = pd.Timestamp(trade["entry_dt"], tz="UTC")
        exit_dt = pd.Timestamp(trade["exit_dt"], tz="UTC")
        entry_price = trade["entry_price"]
        pnl = trade["pnl_net"]
        direction = trade["direction"]

        # Derive exit price from entry price + P&L
        exit_price = _find_exit_price(exit_dt, entry_price, pnl, direction)

        entry_date = mdates.date2num(entry_dt.to_pydatetime())
        exit_date = mdates.date2num(exit_dt.to_pydatetime())

        # Entry marker
        if direction == "long":
            ax.plot(entry_date, entry_price, marker="^", color=LONG_ENTRY_COLOR,
                    markersize=12, markeredgecolor="white", markeredgewidth=0.8,
                    zorder=5)
        else:
            ax.plot(entry_date, entry_price, marker="v", color=SHORT_ENTRY_COLOR,
                    markersize=12, markeredgecolor="white", markeredgewidth=0.8,
                    zorder=5)

        # Exit marker
        exit_color = WIN_COLOR if pnl > 0 else LOSS_COLOR
        ax.plot(exit_date, exit_price, marker="X", color=exit_color,
                markersize=11, markeredgecolor="white", markeredgewidth=0.8,
                zorder=5)

        # Connecting line
        ax.plot([entry_date, exit_date], [entry_price, exit_price],
                color=exit_color, linewidth=1, linestyle=":", alpha=0.6, zorder=3)

        # P&L annotation
        offset_y = 8 if pnl > 0 else -8
        ax.annotate(f"${pnl:+,.2f}", xy=(exit_date, exit_price),
                    xytext=(0, offset_y), textcoords="offset points",
                    fontsize=8, fontweight="bold", color=exit_color,
                    ha="center", va="bottom" if pnl > 0 else "top",
                    zorder=6)


def _find_exit_price(exit_dt, entry_price, pnl_net, direction, point_value=2.0, commission_rt=1.24):
    """
    Derive exit price from entry price and net P&L.
    pnl_net = (exit - entry) * point_value * direction_sign - commission
    """
    pnl_gross = pnl_net + commission_rt  # Approximate: remove commission
    if direction == "long":
        return entry_price + pnl_gross / point_value
    else:
        return entry_price - pnl_gross / point_value


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    plot_last_trades()
