# /strategy:new

Create a new strategy using the Edgerunner scaffold system. This command:

1. Asks for strategy name, type, asset, and timeframe if not provided
2. Runs `python scaffold.py` to generate the full directory structure
3. Opens the strategy.md spec for the strategy-architect to fill in
4. Assigns initial tasks to the team

## Usage

```
/strategy:new "RSI Mean Reversion" --type mean-reversion --asset ETH/USDT --timeframe 4H
```

## Steps

1. Run the scaffold: `python scaffold.py "<name>" --type <type> --asset <asset> --timeframe <timeframe>`
2. As strategy-architect: fill in the Thesis, Signal Logic, and Parameters in strategy.md
3. Create the initial task list for the team
4. Report the scaffold summary and next steps

If arguments are missing, ask the user to clarify before scaffolding.
