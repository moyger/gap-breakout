"""
Custom Backtrader Analyzers
Implements: TradeDurationAnalyzer, PortfolioAnalyzer
"""

from collections import defaultdict

import backtrader as bt


class TradeDurationAnalyzer(bt.Analyzer):
    """
    Track trade durations and R-multiple distribution.
    Trade duration is the strongest predictor of success.
    """

    def start(self):
        self.trades = []
        self.open_trades = {}

    def notify_trade(self, trade):
        if trade.isopen:
            self.open_trades[trade.ref] = {
                "entry_dt": self.strategy.datetime.datetime(),
                "entry_price": trade.price,
                "direction": "long" if trade.size > 0 else "short",
                "size": abs(trade.size),
            }

        if trade.isclosed and trade.ref in self.open_trades:
            entry_info = self.open_trades.pop(trade.ref)
            exit_dt = self.strategy.datetime.datetime()
            duration = exit_dt - entry_info["entry_dt"]

            self.trades.append({
                "entry_dt": entry_info["entry_dt"],
                "exit_dt": exit_dt,
                "direction": entry_info["direction"],
                "entry_price": entry_info["entry_price"],
                "pnl": trade.pnl,
                "pnl_net": trade.pnlcomm,
                "duration_hours": duration.total_seconds() / 3600,
                "duration_bars": int(duration.total_seconds() / 3600),  # 1H bars
            })

    def get_analysis(self):
        if not self.trades:
            return {"total_trades": 0}

        durations = [t["duration_hours"] for t in self.trades]
        pnls = [t["pnl_net"] for t in self.trades]
        winners = [t for t in self.trades if t["pnl_net"] > 0]
        losers = [t for t in self.trades if t["pnl_net"] <= 0]

        return {
            "total_trades": len(self.trades),
            "winners": len(winners),
            "losers": len(losers),
            "win_rate": len(winners) / len(self.trades) if self.trades else 0,
            "avg_duration_hours": sum(durations) / len(durations),
            "min_duration_hours": min(durations),
            "max_duration_hours": max(durations),
            "avg_winner_duration": (
                sum(t["duration_hours"] for t in winners) / len(winners)
                if winners else 0
            ),
            "avg_loser_duration": (
                sum(t["duration_hours"] for t in losers) / len(losers)
                if losers else 0
            ),
            "avg_pnl": sum(pnls) / len(pnls),
            "avg_winner_pnl": (
                sum(t["pnl_net"] for t in winners) / len(winners)
                if winners else 0
            ),
            "avg_loser_pnl": (
                sum(t["pnl_net"] for t in losers) / len(losers)
                if losers else 0
            ),
            "profit_factor": (
                sum(t["pnl_net"] for t in winners) / abs(sum(t["pnl_net"] for t in losers))
                if losers and sum(t["pnl_net"] for t in losers) != 0 else float("inf")
            ),
            "trades": self.trades,
        }


class PortfolioAnalyzer(bt.Analyzer):
    """
    Portfolio-level analyzer for multi-ticker gap breakout strategy.

    Tracks:
    - Per-ticker P&L breakdown
    - Max simultaneous positions
    - Gap day utilization (traded vs skipped)
    - Daily portfolio equity
    """

    params = (
        ("gap_calendar", None),
    )

    def start(self):
        self.starting_equity = self.strategy.broker.getvalue()
        self.daily_equity = {}
        self.per_ticker_pnl = defaultdict(float)
        self.per_ticker_trades = defaultdict(int)
        self.max_simultaneous = 0
        self.current_date = None
        self.gap_days_total = 0
        self.gap_days_traded = set()

        # Count total gap days from calendar
        if self.p.gap_calendar:
            self.gap_days_total = len(self.p.gap_calendar)

    def next(self):
        dt = self.strategy.datetime.date()
        equity = self.strategy.broker.getvalue()

        # Record daily equity (last value of the day wins)
        self.daily_equity[dt] = equity

        # Track max simultaneous positions
        open_count = 0
        for data in self.strategy.datas:
            if self.strategy.getposition(data).size != 0:
                open_count += 1
        self.max_simultaneous = max(self.max_simultaneous, open_count)

    def notify_trade(self, trade):
        if trade.isclosed:
            ticker = trade.data._name
            self.per_ticker_pnl[ticker] += trade.pnlcomm
            self.per_ticker_trades[ticker] += 1

            # Track which gap days we actually traded
            trade_date = self.strategy.datetime.date()
            self.gap_days_traded.add(trade_date)

    def get_analysis(self):
        final_equity = self.strategy.broker.getvalue()
        total_pnl = final_equity - self.starting_equity

        # Sort tickers by P&L
        ticker_breakdown = []
        for ticker in sorted(self.per_ticker_pnl.keys(),
                             key=lambda t: self.per_ticker_pnl[t], reverse=True):
            ticker_breakdown.append({
                "ticker": ticker,
                "pnl": round(self.per_ticker_pnl[ticker], 2),
                "trades": self.per_ticker_trades[ticker],
            })

        return {
            "starting_equity": self.starting_equity,
            "final_equity": round(final_equity, 2),
            "total_pnl": round(total_pnl, 2),
            "total_return_pct": round(total_pnl / self.starting_equity * 100, 2),
            "max_simultaneous_positions": self.max_simultaneous,
            "unique_tickers_traded": len(self.per_ticker_pnl),
            "total_trades": sum(self.per_ticker_trades.values()),
            "gap_days_total": self.gap_days_total,
            "gap_days_traded": len(self.gap_days_traded),
            "gap_utilization_pct": round(
                len(self.gap_days_traded) / self.gap_days_total * 100, 1
            ) if self.gap_days_total > 0 else 0,
            "per_ticker": ticker_breakdown,
            "daily_equity": {str(k): v for k, v in self.daily_equity.items()},
        }
