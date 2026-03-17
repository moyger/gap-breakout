# /backtest:run

Run a quick single backtest for the Trend Catcher ETHUSDT strategy.

## Usage

```
/backtest:run
/backtest:run --start 2025-01-01 --end 2026-03-07
/backtest:run --start 2025-06-01 --end 2025-12-31 --qty 0.2
```

Optional arguments:
- `--start YYYY-MM-DD` — Backtest start date (default: all available data)
- `--end YYYY-MM-DD` — Backtest end date (default: all available data)
- `--capital N` — Starting capital in USD (default: 2000)
- `--qty N` — ETH per trade override (default: 1.0 for backtest, live uses 0.2)

## Steps

1. **Parse arguments** from the user's command. If no dates given, use all available data.

2. **Disable kill switch for clean backtest** — Temporarily set `max_drawdown_pct` to `0` in `config/strategy_ethusd.yaml`. Remember the original value.

3. **Run the backtest** using Python:
   ```bash
   PYTHONPATH=. .venv/bin/python -c "
   from backtest.run_ethusd import run_ethusd_backtest
   report = run_ethusd_backtest(
       start_date='START_DATE' if START_DATE else None,
       end_date='END_DATE' if END_DATE else None,
       initial_capital=CAPITAL,
       qty_override=QTY,
   )
   "
   ```
   Replace START_DATE, END_DATE, CAPITAL, QTY with parsed values. Default qty is 1.0 for backtests.

4. **Restore kill switch** — Set `max_drawdown_pct` back to its original value.

5. **Present results** in a clean table:

   | Metric | Value |
   |---|---|
   | Period | start → end |
   | Final Equity | $X |
   | Total P&L | $X (X%) |
   | Trades | N |
   | Win Rate | X% |
   | Profit Factor | X.XX |
   | Max Drawdown | $X (X%) |
   | Sharpe Ratio | X.XX |
   | Avg P&L/trade | $X |
   | Avg Duration | Xh |

## Important

- Always disable kill switch before running and restore after
- Default qty is 1.0 ETH for backtests (live uses 0.2)
- This is a quick spot-check — for rigorous validation use `/backtest:validate`
