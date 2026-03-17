# /backtest:compare-timeframes

Compare the Trend Catcher strategy across 5 timeframes to find the optimal resolution.

## Usage

```
/backtest:compare-timeframes
```

No arguments needed.

## Steps

1. **Disable kill switch** — Temporarily set `max_drawdown_pct` to `0` in `config/strategy_ethusd.yaml`. Remember the original value.

2. **Run the timeframe comparison:**
   ```bash
   PYTHONPATH=. .venv/bin/python backtest/compare_timeframes.py
   ```
   This tests the strategy across 5 timeframes:
   - **1H** (primary: 1H, pullback: 5-min) — current live config
   - **30m** (primary: 30m, pullback: 5-min)
   - **15m** (primary: 15m, pullback: 3-min)
   - **5m** (primary: 5m, pullback: 1-min)
   - **1m** (primary: 1m, no pullback)

   Parameters auto-scale by timeframe ratio (max_wait, vol_ma_period).

3. **Restore kill switch** — Set `max_drawdown_pct` back to its original value.

4. **Present results** as a comparison table:

   | Timeframe | P&L | Return% | Trades | WR% | PF | Max DD% | Sharpe | Avg PnL | Duration |
   |---|---|---|---|---|---|---|---|---|---|
   | 1H | ... | ... | ... | ... | ... | ... | ... | ... | ... |
   | 30m | ... | ... | ... | ... | ... | ... | ... | ... | ... |
   | ... | ... | ... | ... | ... | ... | ... | ... | ... | ... |

   Highlight the best timeframe by profit factor.

## Important

- Always disable kill switch before running and restore after
- Uses 3-year data and 1.0 ETH qty for statistical significance
- The currently configured live timeframe is 1H
- Lower timeframes generate more trades but may have higher costs
