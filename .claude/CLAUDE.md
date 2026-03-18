# Mabe Gap Breakout — Project Instructions

## What This Is

A systematic gap breakout strategy based on the Dave Mabe philosophy. The system identifies "High-Conviction Gaps" in US equities (Gap >= 3.5%, RVOL >= 2.0, Price > $5) and trades Opening Range Breakouts (ORB) on qualifying stocks.

**Core thesis**: Stocks gapping with high relative volume attract institutional flow. The first 15 minutes define the battleground (opening range). Breakouts from that range, combined with ATR-based stops and time exits, produce positive expectancy.

## Project Structure

```
config/
├── gap_breakout.yaml         # All strategy parameters (gap filter, ORB, risk, costs)

engine/                       # Core strategy logic
├── indicators.py             # EMA, ATR (Wilder's smoothing)
├── gap.py                    # Gap detection, RVOL calculation, gap calendar builder
├── orb.py                    # Opening Range Breakout signal engine
├── session.py                # Session time filtering

backtest/                     # Backtrader-based backtesting
├── gap_orb_strategy.py       # GapBreakoutStrategy (single-ticker bt.Strategy)
├── portfolio_strategy.py     # PortfolioGapBreakoutStrategy (multi-ticker)
├── run_gap.py                # Single-ticker backtest runner
├── run_portfolio.py          # Portfolio backtest runner (multi-phase)
├── commission.py             # US equity cost model (per-share + minimum)
├── analyzers.py              # TradeDurationAnalyzer, PortfolioAnalyzer

data/
├── fetch_equity.py           # US equity data via yfinance (daily + intraday)
├── cache/                    # Cached data files

tests/                        # pytest suite
├── test_indicators.py        # EMA, ATR math
├── test_gap.py               # Gap detection, RVOL, filtering
├── test_orb.py               # ORB engine signals

api/
├── app.py                    # FastAPI application (scanner, backtest, results)

get_gap_candidates.py         # Daily gap scanner (CLI tool)
calculate_expectancy.py       # Post-trade analysis (profit factor, win rate)
Dockerfile                    # Container deployment (Railway, Render, Fly.io)
Procfile                      # Heroku/Railway process definition
PRD.md                        # Product Requirements Document
```

## Critical Rules

1. **Mabe criteria are non-negotiable.** Gap >= 3.5%, RVOL >= 2.0, Price > $5. These three filters define whether a stock is "in play."

2. **ORB logic is time-critical.** The opening range is defined by the first N minutes (default: 15 min) after market open (9:30 ET). Breakout = close above range high. Breakdown = close below range low. Max 1 trade per day per ticker.

3. **Time stop matters.** All trades have a hard exit at 120 minutes OR market close (16:00 ET), whichever comes first. Trade duration is the strongest predictor of success.

4. **Cost estimates must be conservative.** US equities: $0.005/share commission (min $1.00), 0.05% slippage.

## Running Things

```bash
# Tests
PYTHONPATH=. pytest tests/ -v

# Backtest (single ticker)
PYTHONPATH=. python -m backtest.run_gap

# Backtest (portfolio)
PYTHONPATH=. python -m backtest.run_portfolio
PYTHONPATH=. python -m backtest.run_portfolio --universe nasdaq100
PYTHONPATH=. python -m backtest.run_portfolio --universe AAPL,TSLA,NVDA

# Gap scanner
PYTHONPATH=. python get_gap_candidates.py

# API server (local)
PYTHONPATH=. uvicorn api.app:app --reload --port 8000
# Swagger docs at http://localhost:8000/docs
```

## Config

All parameters live in `config/gap_breakout.yaml`:

- `gap_filter.gap_threshold_pct` — minimum gap % (3.5)
- `gap_filter.rvol_threshold` — minimum RVOL (2.0)
- `gap_filter.price_floor` — minimum stock price ($5)
- `orb.range_minutes` — opening range duration (15 min)
- `orb.rr_ratio` — reward:risk ratio (2.0)
- `risk.sl_atr_mult` — stop-loss ATR multiple (1.0)
- `risk.time_exit_mins` — hard time stop (120 min)
- `portfolio.max_positions` — max concurrent positions (5)

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Health check |
| GET | `/api/scan` | Scan for gap candidates (query params: date, universe, gap, rvol, top_n) |
| POST | `/api/backtest` | Run single-ticker backtest (background job) |
| POST | `/api/backtest/portfolio` | Run portfolio backtest (background job) |
| GET | `/api/backtest/status/{job_id}` | Poll backtest job status |
| GET | `/api/results` | List saved backtest results |
| GET | `/api/results/{filename}` | Get specific backtest result |
| POST | `/api/expectancy` | Compute expectancy metrics from trade log |
| GET | `/api/config` | Return current strategy config |

## Deployment

```bash
# Docker (Railway, Render, Fly.io)
docker build -t gap-breakout .
docker run -p 8000:8000 gap-breakout

# Railway
railway up

# Render — set build command: pip install -r requirements.txt
# Render — set start command: uvicorn api.app:app --host 0.0.0.0 --port $PORT
```

## Environment

- Python 3.12+ with `.venv/`
- Data fetched via yfinance, cached in `data/cache/`
- Backtest results saved as JSON in `backtest_results/`

## Slash Commands

- `/strategy:status` — show strategy pipeline status
- `/strategy:backtest` — run backtest validation suite
- `/strategy:iterate` — create new version for parameter/logic changes
- `/backtest:run` — run a backtest
- `/backtest:validate` — validate backtest results

## Key Principles

- Trade duration is the strongest predictor of success — always analyze it
- No strategy goes live without walk-forward validation
- Every version must be fully reproducible from source
- When changing engine logic, write a test first
