# /backtest:compare-sessions

Compare the Trend Catcher strategy across 5 trading session windows to find optimal hours.

## Usage

```
/backtest:compare-sessions
```

No arguments needed.

## Steps

1. **Disable kill switch** — Temporarily set `max_drawdown_pct` to `0` in `config/strategy_ethusd.yaml`. Remember the original value.

2. **Run the session comparison:**
   ```bash
   PYTHONPATH=. .venv/bin/python backtest/compare_sessions.py
   ```
   This tests the strategy across 5 session windows:
   - **US Open**: 09:30–13:00 ET (current live session)
   - **London**: 03:00–07:00 ET
   - **London-US Overlap**: 08:00–12:00 ET
   - **Asian**: 20:00–02:00 ET
   - **Combined**: 08:00–13:00 ET

3. **Restore kill switch** — Set `max_drawdown_pct` back to its original value.

4. **Present results** as a comparison table:

   | Session | P&L | Return% | Trades | WR% | PF | Max DD% | Sharpe | Avg PnL |
   |---|---|---|---|---|---|---|---|---|
   | US Open | ... | ... | ... | ... | ... | ... | ... | ... |
   | London | ... | ... | ... | ... | ... | ... | ... | ... |
   | ... | ... | ... | ... | ... | ... | ... | ... | ... |

   Highlight the best session by profit factor.

## Important

- Always disable kill switch before running and restore after
- Uses 3-year data and 1.0 ETH qty for statistical significance
- The currently configured live session is US Open (0930-1300 ET)
