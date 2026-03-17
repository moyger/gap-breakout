# /strategy:promote

Move a strategy through its lifecycle stages with required quality gates.

## Usage

```
/strategy:promote "RF Breakout" --to paper_trading
```

## Lifecycle Stages

```
development → backtest_validated → paper_trading → live_staging → live_production
```

## Quality Gates

### development → backtest_validated
- [ ] Backtest PASS verdict from backtest-engineer
- [ ] OOS Sharpe > 1.0
- [ ] >100 trades
- [ ] Walk-Forward Efficiency > 0.5
- [ ] No lookahead bias

### backtest_validated → paper_trading
- [ ] Code Review APPROVE from code-reviewer
- [ ] Risk Assessment APPROVED from risk-analyst
- [ ] Position sizing recommendation documented
- [ ] Pine Script and Python parity verified (if dual-env)

### paper_trading → live_staging
- [ ] 30+ days of paper trading data
- [ ] Paper results within 20% of backtest metrics on: Sharpe, win rate, max DD
- [ ] No critical bugs encountered during paper period
- [ ] Manual review by user (human-in-the-loop)

### live_staging → live_production
- [ ] 60+ days of live staging data
- [ ] P&L positive after costs
- [ ] Max drawdown within risk limits
- [ ] Final manual approval by user

## Steps

1. Check current stage in registry
2. Validate all quality gates for the requested promotion
3. If any gate fails, report which gates are blocking and what's needed
4. If all gates pass, update registry status
5. Trigger any post-promotion actions:
   - paper_trading: devops-engineer deploys to paper environment
   - live_staging: risk-analyst sets up monitoring alerts
   - live_production: devops-engineer deploys with rollback plan
