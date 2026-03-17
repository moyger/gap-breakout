# /strategy:status

Display the current state of all strategies in the Edgerunner registry.

## Steps

1. Read `strategies/registry.json`
2. For each strategy, show:
   - Name, version, type
   - Current lifecycle status (development → backtest_validated → paper_trading → live_staging → live_production)
   - Key metrics (Sharpe, max DD, win rate, profit factor) if available
   - Which agents currently have active tasks
   - Environments (Pine Script / Python)
3. Show a summary: total strategies by status, portfolio-level risk if multiple strategies are live
4. Highlight any strategies that have been in `development` for >14 days without promotion

## Format

Present as a clean table or structured summary. Include the pipeline stage visually if possible.
