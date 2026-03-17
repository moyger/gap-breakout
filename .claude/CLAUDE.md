# Trend Catcher — Project Instructions

## What This Is

Trend Catcher is an intraday trend-following strategy that trades MNQ futures (CME) and ETHUSDT perpetuals (Bybit). It uses DEMA-smoothed ATR trailing bands to detect trend flips, then waits for a lower-timeframe pullback before entering. VWAP filters ensure alignment with institutional flow.

**Source of truth**: `trend-catcher-strategy.pine` (Pine Script v6). The Python implementation must maintain exact parity with the Pine Script logic. Every `engine/` module references specific Pine Script line numbers — preserve these references when editing.

## Project Structure

```
config/
├── strategy.yaml           # MNQ config (Apex prop firm, IBKR data, TradersPost execution)
├── strategy_ethusd.yaml    # ETHUSDT config (Bybit, 5x leverage, direct execution)

engine/                     # Core strategy logic (must match Pine Script)
├── indicators.py           # DEMA, ATR, trailing bands (ratchet), VWAP
├── trend.py                # Trend state machine (+1/-1), switch detection
├── signals.py              # Armed state machine — arm/expire/cancel, entry conditions
├── pullback.py             # 5-min pullback detection within 1H bars
├── session.py              # Session time filtering
├── regime.py               # SMA slope regime filter (ETH only)

risk/
├── stops.py                # SL/TP calculation (ATR-based or fixed), trailing stops
├── compliance.py           # Apex prop firm: DrawdownMonitor, ConsistencyRuleChecker, ContractScaler

backtest/                   # Backtrader-based backtesting
├── strategy.py             # TrendCatcherStrategy (bt.Strategy subclass)
├── run.py                  # Main backtest runner (MNQ)
├── run_ethusd.py           # ETH backtest runner
├── feeds.py                # Data feed loading (parquet → bt.feeds)
├── commission.py           # MNQ/ETH cost models
├── analyzers.py            # PropFirmAnalyzer, TradeDurationAnalyzer
├── optimize.py             # Parameter optimization
├── compare_sessions.py     # Session window comparison
├── compare_timeframes.py   # Timeframe comparison
├── validate_ethusd.py      # ETH validation suite

live/                       # MNQ live trading (IBKR + TradersPost)
├── runner.py               # Main loop: IBKR data → indicators → webhook signals
├── monitor.py              # LiveMonitor: equity tracking, kill switch
├── webhook.py              # TradersPost webhook client
├── state.py                # Persistent state (JSON)
├── scheduler.py            # APScheduler-based bar processing

live_crypto/                # ETHUSDT live trading (Bybit direct)
├── runner.py               # Main loop: Bybit klines → indicators → place_order
├── bybit_client.py         # Bybit API wrapper (pybit)
├── monitor.py              # Simplified monitor (no prop firm rules)
├── state.py                # Persistent state

data/
├── fetch.py                # IBKR data pipeline (ib_async), parquet caching
├── fetch_binance.py        # Bybit/Binance kline fetcher
├── cache/                  # Parquet files (1-min bars, resampled)

tests/                      # pytest suite
├── test_indicators.py      # DEMA, ATR, trailing band math
├── test_signals.py         # Armed state machine transitions
├── test_entries.py         # Entry condition logic
├── test_compliance.py      # Prop firm rules
├── test_regime.py          # Regime filter

strategy.md                 # Full strategy spec (thesis, signal logic, filters, risk)
trend-catcher-strategy.pine # Pine Script v6 source (canonical)
```

## Critical Rules

1. **Pine Script parity is non-negotiable.** Every `engine/` module cites Pine Script line numbers. When changing signal logic, update both Pine Script and Python. When in doubt, the Pine Script is correct.

2. **Processing order matters.** The ArmedStateMachine in `engine/signals.py` must process in this exact order per bar: (1) arm on trend switch, (2) expire if waited too long, (3) cancel on opposite signal. Changing this order breaks parity.

3. **Cost estimates must be conservative.** MNQ all-in: $1.94/round-trip. ETH: 0.02% + 2bps slippage. Overestimate rather than underestimate.

4. **Prop firm compliance (MNQ).** Apex $50K account: $2,500 max trailing drawdown, kill switch at 90% ($2,250), 30% consistency rule, 10 contract max (5 below scaling threshold).

## Running Things

```bash
# Tests
PYTHONPATH=. .venv/bin/python -m pytest tests/ -v

# Backtest (MNQ)
.venv/bin/python -m backtest.run

# Backtest (ETHUSDT)
.venv/bin/python -m backtest.run_ethusd

# Live MNQ (requires IBKR Gateway on localhost:4002)
.venv/bin/python -m live.runner          # live
.venv/bin/python -m live.runner --test   # simulate

# Live ETHUSDT
./start_live.sh --preflight              # pre-flight checks
./start_live.sh --simulate               # dry run (no API)
./start_live.sh --test                   # testnet
./start_live.sh                          # mainnet

# Simulation (no external connections)
PYTHONPATH=. .venv/bin/python -m live_crypto --simulate
```

## Config

All strategy parameters live in `config/strategy.yaml` (MNQ) and `config/strategy_ethusd.yaml` (ETH). Key parameters:

- `trend_catcher.atr_length/atr_multiplier/smoothing_period` — core indicator params
- `entry.max_wait_bars` — armed state expiry (bars before pullback times out)
- `risk.sl_atr_mult / rr_ratio` — stop-loss and reward:risk
- `filters.*` — VWAP, session, volume, regime toggles

## Environment

- Python 3.12+ with `.venv/`
- `.env` holds `TRADERSPOST_WEBHOOK_URL`, `BYBIT_API_KEY`, `BYBIT_API_SECRET`
- Data cached as parquet in `data/cache/`
- Backtest results saved as JSON in `backtest_results/`

## Slash Commands

- `/strategy:status` — show strategy pipeline status
- `/strategy:backtest` — run backtest validation suite
- `/strategy:iterate` — create new version for parameter/logic changes
- `/strategy:promote` — move strategy through lifecycle stages
- `/backtest:run` — run a backtest
- `/backtest:validate` — validate backtest results
- `/backtest:compare-sessions` — compare session windows
- `/backtest:compare-timeframes` — compare timeframe variants

## Key Principles

- Trade duration is the strongest predictor of success — always analyze it
- No strategy goes live without walk-forward validation
- Every version must be fully reproducible from source
- When changing engine logic, write a test first, verify against Pine Script
