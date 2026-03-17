# /strategy:iterate

Create a new version of an existing strategy, inheriting from the previous version.

## Usage

```
/strategy:iterate "RF Breakout" --changes "Add volatility regime filter, optimize duration exit"
```

## Steps

1. Read `strategies/registry.json` to find the strategy and its current version
2. Copy the current version directory to a new version directory (vN → vN+1)
3. Update the strategy.md with:
   - New version number
   - Changelog entry describing what's being changed
   - Reset the module assignment checkboxes
4. Update config.json with the new version
5. Update the registry to point to the new version
6. Preserve the old version's backtest results for comparison
7. As strategy-architect: review the proposed changes against the thesis
8. Assign tasks to relevant agents based on what changed:
   - Signal logic change → backtest-engineer needs full re-validation
   - Parameter tuning only → backtest-engineer runs targeted optimization
   - Cost model change → cost-model-engineer + backtest-engineer
   - Any code change → code-reviewer

## Key Rule

Always run a comparison backtest: new version vs previous version. The backtest-engineer should report the delta on all key metrics.
