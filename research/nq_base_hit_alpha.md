# NQ Base-Hit Alpha Strategy Research

## Executive Summary

A high-frequency, high-win-rate strategy for NQ/MNQ futures targeting **10-20 point captures** per trade. Unlike the existing Trend Catcher (swing-style, 4:1 R:R, multi-hour holds), this strategy prioritizes **consistency over magnitude** — small, repeatable wins with tight risk control.

**Target Profile:**
| Metric | Target |
|--------|--------|
| Points per trade | 10-20 NQ pts |
| Win rate | 65-72% |
| Hold time | 5-45 minutes |
| Stop loss | 8-12 points |
| Trades per day | 2-5 |
| Daily P&L (MNQ, 2 ct) | $40-$160 net |
| Profit factor | 1.5-2.0 |

---

## 1. Why Base Hits on NQ?

### 1.1 NQ Microstructure Supports Small Moves

NQ futures exhibit consistent intraday characteristics:
- **Average daily range (ADR):** 250-400+ points in current volatility regime
- **10-20 point moves** occur **dozens of times per session** — these are "noise" for swing traders but reliable harvesting opportunities
- **Mean reversion dominance** at the 1-5 minute timeframe — price oscillates around VWAP/POC with high frequency
- **MNQ tick value:** $0.50/tick (0.25pt), so 10 pts = $20/contract, 20 pts = $40/contract

### 1.2 Edge Over Existing Trend Catcher

The Trend Catcher strategy:
- Uses 1H bars with ATR trailing bands
- Targets 4:1 R:R (large moves, 80+ point targets)
- Win rate ~45-55%, fewer trades
- Holds for hours

The base-hit approach is **complementary**, not competitive:
- Uses 1-5 min bars
- Targets 1:1 to 2:1 R:R (10-20pt target, 8-12pt stop)
- Win rate 65%+ compensates for smaller R:R
- Multiple daily opportunities diversify daily P&L

---

## 2. Strategy Candidates (Ranked)

### 2.1 VWAP Mean Reversion (PRIMARY — Recommended)

**Thesis:** NQ reverts to VWAP after overextension. Institutional algorithms anchor to VWAP, creating gravitational pull. When price deviates 15-30 points from VWAP and shows exhaustion, fade the move for a 10-20 point snap-back.

**Entry Rules:**
```
Timeframe: 3-minute bars (balance between noise filtering and responsiveness)

LONG Entry:
  1. Price is > 15 points below VWAP (overextended to downside)
  2. RSI(8) on 3-min < 25 (oversold)
  3. Current bar closes above previous bar's high (reversal candle)
  4. NOT within first 15 minutes of RTH open (avoid opening chaos)
  5. Volume on reversal bar > 1.2x 20-bar average (confirmation)

SHORT Entry:
  1. Price is > 15 points above VWAP (overextended to upside)
  2. RSI(8) on 3-min > 75 (overbought)
  3. Current bar closes below previous bar's low (reversal candle)
  4. NOT within first 15 minutes of RTH open
  5. Volume on reversal bar > 1.2x 20-bar average
```

**Exit Rules:**
```
Take Profit: VWAP touch OR +15 points, whichever comes first
Stop Loss:   10 points from entry (fixed)
Time Exit:   Close after 30 minutes if neither SL nor TP hit
Partial:     Take 50% at +10 points, trail remainder to VWAP
```

**Why This Works:**
- VWAP is the most-watched level by institutional algos on NQ
- 15+ point deviations from VWAP revert ~65-70% of the time during RTH
- RSI filter ensures we only trade when momentum is exhausted
- The reversal candle confirms the turn has started (not catching a falling knife)
- Volume spike validates institutional participation in the reversal

**Parameters to Optimize:**
| Parameter | Range | Default |
|-----------|-------|---------|
| vwap_deviation_pts | 10-25 | 15 |
| rsi_period | 5-14 | 8 |
| rsi_oversold | 20-30 | 25 |
| rsi_overbought | 70-80 | 75 |
| bar_tf_minutes | 1-5 | 3 |
| tp_points | 10-20 | 15 |
| sl_points | 8-15 | 10 |
| time_exit_minutes | 15-45 | 30 |
| volume_mult | 1.0-1.5 | 1.2 |

---

### 2.2 Opening Range Breakout (ORB) — Scalp Variant

**Thesis:** The first 15 minutes of RTH (9:30-9:45 ET) establish a range. A breakout beyond this range, confirmed by volume, captures the initial directional move for 10-20 points before mean reversion kicks in.

**Entry Rules:**
```
Timeframe: 1-minute bars during setup, 3-minute for management

Setup Phase (9:30-9:45 ET):
  - Record 15-minute opening range high (ORH) and low (ORL)
  - Calculate range size: must be 10-40 points (filter out extremes)

LONG Entry (9:45-10:30 ET):
  1. Price breaks above ORH by 2 points (buffer to avoid fakeouts)
  2. Close of breakout bar is in upper 30% of its range (strong close)
  3. VWAP is below current price (alignment)
  4. OR range is < 30 points (tight range = more explosive breakout)

SHORT Entry (9:45-10:30 ET):
  1. Price breaks below ORL by 2 points
  2. Close of breakout bar is in lower 30% of its range
  3. VWAP is above current price
  4. OR range is < 30 points
```

**Exit Rules:**
```
Take Profit: 15 points (1x OR range if smaller)
Stop Loss:   Opposite side of OR (max 12 points, skip if wider)
Time Exit:   Close by 10:30 ET regardless
Partial:     None (quick in-and-out)
```

**Why This Works:**
- Opening range captures overnight order flow being resolved
- NQ's 15-min ORB has historically been one of the most studied setups
- The range size filter (10-40pt) avoids gap days and choppy opens
- Time cutoff at 10:30 avoids the mid-morning reversal zone

**Risk:** Lower frequency (1 trade/day max). Failure rate higher on FOMC/CPI days.

---

### 2.3 Micro-Pullback Trend Continuation

**Thesis:** When NQ is trending intraday (as detected by the existing Trend Catcher on 1H), trade 3-5 minute pullbacks within the trend for 10-20 point continuations. This **layers on top of the existing system** rather than replacing it.

**Entry Rules:**
```
Timeframe: 5-minute bars, with 1H trend context

LONG Entry (1H trend = bullish):
  1. 1H Trend Catcher line is bullish (trend == +1)
  2. 5-min price pulls back to 5-min EMA(20)
  3. 5-min RSI(8) dips below 40 then crosses back above 40
  4. Price is above VWAP
  5. Entry on the bar that crosses back above EMA(20)

SHORT Entry (1H trend = bearish):
  1. 1H Trend Catcher line is bearish (trend == -1)
  2. 5-min price pulls back to 5-min EMA(20)
  3. 5-min RSI(8) rises above 60 then crosses back below 60
  4. Price is below VWAP
  5. Entry on the bar that crosses back below EMA(20)
```

**Exit Rules:**
```
Take Profit: 15 points
Stop Loss:   Pullback low/high + 2 points (max 12 points)
Time Exit:   Close after 20 minutes
Trail:       After +10 points, trail stop to entry (breakeven)
```

**Advantage:** Uses existing Trend Catcher infrastructure. Adds trades during confirmed trends without conflicting signals.

---

### 2.4 VWAP Band Scalp (Simplest Implementation)

**Thesis:** Use standard deviation bands around VWAP (1SD and 2SD). Trade bounces off the bands back toward VWAP.

**Entry Rules:**
```
Timeframe: 3-minute bars

LONG: Price touches lower 2SD VWAP band, next bar closes green
SHORT: Price touches upper 2SD VWAP band, next bar closes red
Filter: Only trade between 10:00-15:00 ET (avoid open/close volatility)
```

**Exit:** Target = VWAP (or 1SD band if entry was from 2SD). Stop = 3 points beyond the band.

**Simplicity advantage:** Very few parameters, clear mechanical rules.

---

## 3. Recommended Strategy: VWAP Mean Reversion + ORB Hybrid

Combine Strategy 2.1 (VWAP Mean Reversion) as the **primary** signal generator with Strategy 2.2 (ORB) as a **morning-only overlay**:

### Daily Schedule:
```
09:30-09:45 ET  — ORB Setup: Record opening range
09:45-10:30 ET  — ORB Window: Trade breakout if valid (1 trade max)
10:00-15:30 ET  — VWAP Reversion: Trade deviations from VWAP (2-4 trades)
15:30-16:00 ET  — No new entries (close approaching, widen spreads)
```

### Combined Risk Rules:
```
Max daily trades:     5
Max daily loss:       $100 (MNQ, 2 contracts) → 25 points
Max concurrent:       1 position
Max loss streak halt: 3 consecutive losses → stop for 30 minutes
```

---

## 4. Session Timing Analysis

### Best Windows for 10-20pt Moves on NQ:

| Window | Quality | Notes |
|--------|---------|-------|
| 09:45-10:30 ET | A+ | Post-open momentum, ORB breakouts |
| 10:00-11:30 ET | A | VWAP reversion setups form after initial range |
| 11:30-13:00 ET | C | Lunch lull, low volume, choppy — AVOID |
| 13:00-14:00 ET | B | Afternoon pickup, bond market activity |
| 14:00-15:00 ET | A | Institutional repositioning, trend resumption |
| 15:30-16:00 ET | B- | MOC flow, but unpredictable — avoid new entries |

### Days to Avoid or Reduce Size:
- **FOMC days** (announcement + 30 min after): extreme vol, stop-hunting
- **CPI/NFP release days** (8:30 ET): pre-market gap, opening range unreliable
- **Triple witching**: unusual volume patterns
- **Monday opens**: gap risk from weekend, wait for first 30 min

---

## 5. Implementation Plan

### 5.1 New Modules Required

```
engine/
├── vwap_reversion.py    # VWAP deviation calc, RSI, reversal detection
├── orb.py               # Opening range tracking, breakout detection
├── base_hit_signals.py  # Combined signal generator (VWAP + ORB)

config/
├── strategy_base_hit.yaml  # Base-hit specific parameters

backtest/
├── strategy_base_hit.py    # Backtrader strategy for base-hit
├── run_base_hit.py         # Backtest runner
```

### 5.2 Reusable From Existing Codebase

| Module | Reuse |
|--------|-------|
| `engine/indicators.py` | VWAP calculation (already implemented) |
| `engine/session.py` | Session time filtering |
| `risk/stops.py` | `compute_bracket()` for fixed-point SL/TP |
| `risk/compliance.py` | Prop firm compliance (unchanged) |
| `backtest/feeds.py` | Data feed loading |
| `backtest/commission.py` | MNQ cost model ($1.94/RT) |
| `backtest/analyzers.py` | TradeDurationAnalyzer, PropFirmAnalyzer |
| `data/fetch.py` | IBKR data pipeline |

### 5.3 New Indicators to Implement

```python
# engine/vwap_reversion.py

def compute_vwap_deviation(close, vwap):
    """Distance from VWAP in points."""
    return close - vwap

def compute_vwap_bands(vwap, volume, close, num_std=2):
    """Standard deviation bands around VWAP."""
    # Cumulative VWAP with rolling std bands
    ...

def compute_rsi(close, period=8):
    """RSI for mean-reversion timing."""
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1/period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, adjust=False).mean()
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def detect_reversal_bar(open_, high, low, close, direction):
    """Detect reversal candle pattern."""
    if direction == "long":
        # Current close > previous high (bullish engulfing-like)
        return close > close.shift(1).where(close.shift(1) > open_.shift(1), high.shift(1))
    else:
        return close < close.shift(1).where(close.shift(1) < open_.shift(1), low.shift(1))
```

### 5.4 Config Template

```yaml
# config/strategy_base_hit.yaml

instrument:
  symbol: MNQ
  exchange: CME
  point_value: 2.0
  tick_size: 0.25

base_hit:
  bar_tf: "3min"

  # VWAP Reversion
  vwap_deviation_threshold: 15    # points from VWAP to trigger
  rsi_period: 8
  rsi_oversold: 25
  rsi_overbought: 75
  reversal_bar_required: true
  volume_confirmation_mult: 1.2   # volume > 1.2x 20-bar avg

  # Opening Range Breakout
  orb_enabled: true
  orb_window_minutes: 15          # 9:30-9:45 ET
  orb_buffer_points: 2            # breakout must exceed range by 2pts
  orb_max_range: 30               # skip if OR > 30 points
  orb_min_range: 10               # skip if OR < 10 points
  orb_cutoff_time: "1030"         # no ORB entries after 10:30 ET

risk:
  tp_points: 15                   # take profit target
  sl_points: 10                   # fixed stop loss
  partial_exit_points: 10         # take 50% at this level
  partial_exit_pct: 0.5           # fraction to exit early
  time_exit_minutes: 30           # max hold time
  trail_after_partial: true       # trail remainder after partial

  max_daily_trades: 5
  max_daily_loss_dollars: 100     # per 2 contracts
  max_consecutive_losses: 3       # pause after 3 losses
  pause_minutes: 30               # cooldown after loss streak

session:
  active_start: "0945"            # ET — after opening range
  active_end: "1530"              # ET — before close
  avoid_lunch: true
  lunch_start: "1130"
  lunch_end: "1300"
  timezone: "America/New_York"

costs:
  commission_per_contract: 0.62
  exchange_fees: 0.32
  slippage_ticks: 1
  # All-in: $1.94/round-trip per contract

prop_firm:
  name: "apex"
  account_size: 50000
  max_trailing_drawdown: 2500
  kill_switch_threshold: 0.90
  consistency_rule: 0.30
  max_contracts: 10
```

---

## 6. Expected Performance (Conservative Estimates)

### Per Trade (2 MNQ contracts):
```
Average Winner: +15 pts × $2 × 2 contracts = $60.00
Average Loser:  -10 pts × $2 × 2 contracts = -$40.00
Cost per trade: $1.94 × 2 = $3.88

Net Winner: $60.00 - $3.88 = $56.12
Net Loser:  -$40.00 - $3.88 = -$43.88
```

### Daily (at 68% win rate, 3 trades/day):
```
Expected winners: 3 × 0.68 = 2.04 trades
Expected losers:  3 × 0.32 = 0.96 trades

Daily E[V] = (2.04 × $56.12) - (0.96 × $43.88) = $114.49 - $42.12 = $72.37/day

Monthly (20 trading days): ~$1,447
Annualized: ~$17,370
```

### Expectancy per trade:
```
E = (0.68 × $56.12) + (0.32 × -$43.88) = $38.16 - $14.04 = $24.12/trade
```

### Risk-Adjusted Metrics (targets):
```
Sharpe (daily):     > 1.5
Profit Factor:      > 1.5
Max Drawdown:       < $500 (MNQ, 2 contracts)
Recovery Factor:    > 3.0
```

---

## 7. Validation Requirements

Before going live, this strategy must pass:

1. **In-sample backtest** (70% of data): Profit factor > 1.5, win rate > 60%
2. **Out-of-sample test** (30% of data): Profit factor > 1.3, win rate > 58%
3. **Walk-forward analysis**: Walk-forward efficiency > 0.5
4. **Monte Carlo simulation** (1000 runs): 95th percentile max drawdown < $1,000
5. **Cost sensitivity**: Strategy remains profitable at 2x estimated costs
6. **Prop firm compliance**: Passes Apex $50K rules (trailing DD, consistency)
7. **Trade duration analysis**: Average hold < 45 minutes, no trades > 2 hours

---

## 8. Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| VWAP deviation doesn't revert (trend day) | Multiple stop-outs | Max 3 consecutive losses → pause. Daily loss cap. |
| ORB fakeout | Single trade loss | Tight stop, volume confirmation, buffer above range |
| Slippage > estimated | Reduced edge | Use limit orders for entry, market for stops. Test at 2x slippage. |
| Low volatility regime (ADR < 150pt) | Fewer setups, tighter ranges | Increase VWAP deviation threshold, reduce position size |
| High volatility regime (ADR > 500pt) | Wider stops needed | Scale SL/TP with ATR (adaptive mode), reduce to 1 contract |
| Correlation with Trend Catcher | Double exposure | Don't run both strategies simultaneously on same account |

---

## 9. Next Steps

1. **Implement `engine/vwap_reversion.py`** — RSI, VWAP deviation, reversal bar detection
2. **Implement `engine/orb.py`** — Opening range tracker, breakout detection
3. **Create `config/strategy_base_hit.yaml`** — Parameters as specified above
4. **Build `backtest/strategy_base_hit.py`** — Backtrader strategy class
5. **Run backtests** on 1-year MNQ 1-min data (resample to 3-min)
6. **Optimize** VWAP deviation threshold, RSI period, TP/SL points
7. **Walk-forward validate** with 70/30 split
8. **Paper trade** for 2 weeks minimum before live
