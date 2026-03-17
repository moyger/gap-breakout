This PRD is designed for a **Product Designer's workflow**: high emphasis on modularity, clean data visualization, and systematic logic. Since you are building this with **Claude Code**, the requirements focus on creating "Skill" files that Claude can execute to fetch data and run backtests.

---

# PRD: Project "Mabe-Gap" – Systematic Gap Breakout Tool

## 1. Executive Summary
A systematic trading tool built to identify, backtest, and monitor "High-Conviction Gaps" based on the Dave Mabe philosophy. The tool will focus on stocks "in play" (Price > $5, Gap > 3.5%, RVOL > 2.0) and provide a framework for testing Opening Range Breakouts (ORB) on the NQ/MNQ and US Equities.

## 2. Target Audience & Market
* **Primary User:** Senior Product Designer (Systematic Trader).
* **Goal:** Move from discretionary intuition to a "Lazy Trader" automated workflow.
* **Platform:** macOS (Local development via Claude Code).

---

## 3. Core Logic (The "Mabe" DNA)
The system must adhere to three non-negotiable filters:
1.  **The 3.5% Rule:** Only consider assets gapping $\pm 3.5\%$ from the previous day's close.
2.  **Relative Volume (RVOL):** Must be $> 2.0$ compared to the average volume of the same time window over the last 10 days.
3.  **The Time Stop:** All trades must have a hard exit at a pre-defined time (e.g., 2 hours post-entry or Market Close).

---

## 4. Technical Requirements

### 4.1 Data Architecture
* **Primary Engine:** Python 3.11+.
* **Libraries:** `vectorbt` (for backtesting), `pandas` (data manipulation), `yfinance` or `ib_insync` (data sourcing).
* **Environment:** Optimized for Claude Code terminal execution.

### 4.2 Module Breakdown (The "Skills")
| Skill Name | Purpose | Input |
| :--- | :--- | :--- |
| `get_gap_candidates.py` | Scans the universe for stocks meeting the 3.5% / RVOL criteria. | Market Cap, Price Floor |
| `backtest_orb.py` | Runs a VectorBT backtest on 5m/15m Opening Range Breakouts. | Ticker, Lookback Period |
| `calculate_expectancy.py` | Computes Profit Factor, Win Rate, and "Mabe-style" Time-Stop efficiency. | Trade Log (CSV) |

---

## 5. Functional Specifications

### 5.1 The Scanner (Daily Workflow)
* The script should fetch the "Pre-market" or "Opening" bar data.
* Calculate: $Gap\% = \frac{Open_{today} - Close_{yesterday}}{Close_{yesterday}}$.
* Filter out any ticker where $RVOL < 2.0$.
* **Output:** A Markdown table listing the "Top 5 Gaps" with their news catalysts (if available).

### 5.2 The Backtester (Research Workflow)
* **Entry Trigger:** Price crosses above the high of the first 15-minute candle.
* **Stop Loss:** $1 \times ATR$ (Average True Range) of the last 14 periods.
* **Exit:** 16:00 EST (Market Close) or after 120 minutes of trade duration.
* **Visualization:** Generate a clean Matplotlib plot of the Equity Curve and Drawdown.

---

## 6. Design & UX Constraints (Designer-Specific)
* **Terminal Output:** Use `rich` or `cli-table` for clean, readable CLI output.
* **Naming Conventions:** All strategy parameters must be clearly labeled (e.g., `GAP_THRESHOLD`, `TIME_EXIT_MINS`).
* **Error Handling:** If an API limit is hit (e.g., Yahoo Finance), the tool should gracefully suggest a 60-second sleep.

---

## 7. Future Roadmap (The "Sentinel" Integration)
* **Phase 2:** Integrate results into the **Sentinel** Second Brain (Obsidian/Notion).
* **Phase 3:** Real-time alerts via Telegram when an NQ/MNQ gap setup triggers.
* **Phase 4:** Connect to **Interactive Brokers** via `ib_insync` for automated paper trading.

---

## 8. Success Metrics
* **Speed:** A 1-year backtest on a single ticker should run in $< 2$ seconds using VectorBT.
* **Clarity:** Claude Code should be able to iterate on the strategy by simply being told: *"Increase the gap threshold to 5% and re-run."*

