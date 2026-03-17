# /backtest:validate

Run the full 8-section validation suite for the Trend Catcher ETHUSDT strategy.

## Usage

```
/backtest:validate
```

No arguments needed — uses config from `config/strategy_ethusd.yaml` and 3-year data from `data/cache/`.

## Steps

1. **Disable kill switch for clean backtest** — The kill switch is a live-only safety layer and must not interfere with backtest results. Temporarily set `max_drawdown_pct` to `0` in `config/strategy_ethusd.yaml` using the Edit tool. Remember the original value to restore later.

2. **Run the validation suite:**
   ```bash
   PYTHONPATH=. .venv/bin/python backtest/validate_ethusd.py
   ```
   This takes ~100 seconds and runs:
   - **Section A**: IS/OOS split (70/30) — FULL, IS, and OOS backtests
   - **Section B**: Walk-Forward Analysis (5-fold rolling)
   - **Section C**: Monte Carlo Simulation (1000 bootstraps)
   - **Section D**: Bias Detection (10 checks)
   - **Section E**: Trade Duration Analysis
   - **Section F**: Statistical Significance Testing
   - **Section G**: Regime Analysis (trending up/down, ranging, high/low vol)
   - **Section H**: Alpha Decay Analysis

3. **Restore kill switch** — Set `max_drawdown_pct` back to its original value (typically `20.0`).

4. **Present results** in this format:

   ### Verdict: PASS / FAIL / INCONCLUSIVE

   | Metric | FULL | IS (70%) | OOS (30%) |
   |---|---|---|---|
   | Period | ... | ... | ... |
   | Trades | ... | ... | ... |
   | Win Rate | ... | ... | ... |
   | Profit Factor | ... | ... | ... |
   | Total P&L | ... | ... | ... |
   | Max Drawdown | ... | ... | ... |
   | Sharpe | ... | ... | ... |

   ### Quality Gates
   List each PASS/FAIL/WARN check from the verdict.

   ### Regime Breakdown
   Table of regime performance (trending up, trending down, ranging, high vol, low vol).

   ### Monte Carlo
   P(profitable), 95th percentile DD, PnL CI.

   ### Statistical Significance
   p-value, PF confidence interval.

5. **Note the report path** — JSON report is saved to `backtest_results/`.

## Important

- Always disable kill switch before running and restore it after
- The validation uses `qty_override=1.0` ETH internally for statistical significance (live uses 0.2 ETH)
- Capital is $2,000 with 5x leverage to match live conditions
- If the run fails, check that 3-year parquet data exists in `data/cache/`
