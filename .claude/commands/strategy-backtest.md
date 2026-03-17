# /strategy:backtest

Run the full backtest validation suite for a strategy.

## Usage

```
/strategy:backtest "RF Breakout" --version v5 --period 2024-01-01:2025-12-31 --asset BTC/USDT
```

## Steps (as backtest-engineer)

1. Load the strategy config from `strategies/<slug>/<version>/config.json`
2. Load the cost model from cost-model-engineer (or use config defaults)
3. Run the validation suite:

### Validation Suite

a. **In-Sample Backtest**
   - Run on 70% of data
   - Record all metrics: Sharpe, Sortino, win rate, profit factor, max DD, avg duration

b. **Out-of-Sample Test**
   - Run on remaining 30% (never seen during development)
   - Compare IS vs OOS metrics — flag if OOS Sharpe < 50% of IS Sharpe

c. **Walk-Forward Optimization**
   - 5-fold rolling window
   - Track parameter stability across windows
   - Calculate Walk-Forward Efficiency (WFE = OOS performance / IS performance)

d. **Monte Carlo Simulation**
   - 1000 randomized trade sequences
   - Report 95th percentile max drawdown
   - Report confidence interval on Sharpe ratio

e. **Bias Detection**
   - Scan for lookahead bias patterns
   - Check data access patterns in both Pine Script and Python
   - Verify train/test data boundaries

f. **Trade Duration Analysis**
   - Duration vs. outcome correlation
   - Optimal holding period identification
   - Duration-filtered performance (what if we exit earlier/later?)

4. Generate the backtest report and save to `strategies/<slug>/<version>/backtest_results/`
5. Update the registry with the latest metrics
6. Report verdict: PASS / FAIL / INCONCLUSIVE with detailed reasoning

## Pass Criteria

- OOS Sharpe > 1.0
- Walk-Forward Efficiency > 0.5
- >100 trades in OOS period
- No lookahead bias detected
- Profit factor > 1.3 after costs
- Max drawdown < 25%
