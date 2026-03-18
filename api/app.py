"""
Mabe Gap Breakout — FastAPI Application

Endpoints:
  GET  /health              — Health check
  GET  /api/scan             — Scan for today's gap candidates
  POST /api/backtest         — Run single-ticker backtest
  POST /api/backtest/portfolio — Run portfolio backtest
  GET  /api/results          — List saved backtest results
  GET  /api/results/{filename} — Get a specific backtest result
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import yaml
from fastapi import FastAPI, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Mabe Gap Breakout API",
    description="Systematic gap breakout strategy — scanner, backtester, and analytics",
    version="1.0.0",
)

RESULTS_DIR = Path("backtest_results")
CONFIG_PATH = Path("config/gap_breakout.yaml")


def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    return {
        "status": "ok",
        "strategy": "Mabe Gap Breakout",
        "timestamp": datetime.now().isoformat(),
    }


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------

class ScanResponse(BaseModel):
    scan_date: str
    universe: str
    gap_threshold_pct: float
    rvol_threshold: float
    candidates: list[dict]
    total_scanned: int


@app.get("/api/scan", response_model=ScanResponse)
def scan_candidates(
    date: str | None = Query(None, description="Scan date YYYY-MM-DD (default: today)"),
    universe: str = Query("sp500", description="sp500, nasdaq100, or comma-separated tickers"),
    gap: float | None = Query(None, description="Override gap threshold %"),
    rvol: float | None = Query(None, description="Override RVOL threshold"),
    top_n: int = Query(5, description="Number of top candidates to return"),
):
    """Scan for gap candidates meeting Mabe criteria."""
    import pandas as pd
    from data.fetch_equity import fetch_daily, get_sp500_tickers, get_nasdaq100_tickers
    from engine.gap import scan_universe

    config = load_config()
    gap_cfg = config["gap_filter"]

    gap_threshold = gap or gap_cfg["gap_threshold_pct"]
    rvol_threshold = rvol or gap_cfg["rvol_threshold"]
    scan_date = date or datetime.now().strftime("%Y-%m-%d")

    # Resolve universe
    if universe == "sp500":
        tickers = get_sp500_tickers()
    elif universe == "nasdaq100":
        tickers = get_nasdaq100_tickers()
    else:
        tickers = [t.strip().upper() for t in universe.split(",")]

    # Fetch daily data (need ~15 days for RVOL lookback)
    lookback_start = (
        pd.Timestamp(scan_date) - pd.Timedelta(days=30)
    ).strftime("%Y-%m-%d")

    daily_data = {}
    for ticker in tickers:
        try:
            df = fetch_daily(
                ticker, lookback_start, scan_date,
                cache_dir=config["data"]["cache_dir"],
            )
            if not df.empty:
                daily_data[ticker] = df
        except Exception:
            continue

    # Scan
    candidates_df = scan_universe(
        tickers=list(daily_data.keys()),
        daily_data=daily_data,
        date=scan_date,
        gap_threshold_pct=gap_threshold,
        rvol_threshold=rvol_threshold,
        price_floor=gap_cfg["price_floor"],
        rvol_lookback=gap_cfg["rvol_lookback_days"],
        top_n=top_n,
    )

    candidates = candidates_df.to_dict(orient="records") if not candidates_df.empty else []

    return ScanResponse(
        scan_date=scan_date,
        universe=universe,
        gap_threshold_pct=gap_threshold,
        rvol_threshold=rvol_threshold,
        candidates=candidates,
        total_scanned=len(daily_data),
    )


# ---------------------------------------------------------------------------
# Backtest — Single Ticker
# ---------------------------------------------------------------------------

class BacktestRequest(BaseModel):
    ticker: str = Field(..., description="Stock symbol (e.g. AAPL)")
    start_date: str | None = Field(None, description="Start date YYYY-MM-DD")
    end_date: str | None = Field(None, description="End date YYYY-MM-DD")
    initial_capital: float = Field(100_000.0, description="Starting capital")
    interval: str = Field("5m", description="Intraday bar interval")


class BacktestResponse(BaseModel):
    status: str
    message: str
    report: dict | None = None


# Store for background job results
_backtest_jobs: dict[str, dict] = {}


def _run_backtest_job(job_id: str, request: BacktestRequest):
    """Run backtest in background and store result."""
    try:
        from backtest.run_gap import run_gap_backtest, save_report

        report = run_gap_backtest(
            ticker=request.ticker,
            start_date=request.start_date,
            end_date=request.end_date,
            initial_capital=request.initial_capital,
            interval=request.interval,
        )
        save_report(report)
        _backtest_jobs[job_id] = {"status": "completed", "report": report}
    except Exception as e:
        logger.exception(f"Backtest job {job_id} failed")
        _backtest_jobs[job_id] = {"status": "failed", "error": str(e)}


@app.post("/api/backtest", response_model=BacktestResponse)
def run_backtest(request: BacktestRequest, background_tasks: BackgroundTasks):
    """
    Run a single-ticker gap breakout backtest.

    For long-running backtests, this returns immediately with a job_id.
    Poll GET /api/backtest/status/{job_id} for results.
    """
    job_id = f"{request.ticker}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    _backtest_jobs[job_id] = {"status": "running"}
    background_tasks.add_task(_run_backtest_job, job_id, request)

    return BacktestResponse(
        status="accepted",
        message=f"Backtest started for {request.ticker}. Job ID: {job_id}",
        report={"job_id": job_id},
    )


@app.get("/api/backtest/status/{job_id}")
def backtest_status(job_id: str):
    """Check the status of a background backtest job."""
    if job_id not in _backtest_jobs:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return _backtest_jobs[job_id]


# ---------------------------------------------------------------------------
# Backtest — Portfolio
# ---------------------------------------------------------------------------

class PortfolioBacktestRequest(BaseModel):
    universe: str = Field("sp500", description="sp500, nasdaq100, or comma-separated")
    start_date: str | None = Field(None, description="Start date YYYY-MM-DD")
    end_date: str | None = Field(None, description="End date YYYY-MM-DD")
    initial_capital: float = Field(100_000.0, description="Starting capital")
    max_positions: int = Field(5, description="Max simultaneous positions")
    interval: str = Field("5m", description="Intraday bar interval")


def _run_portfolio_job(job_id: str, request: PortfolioBacktestRequest):
    """Run portfolio backtest in background."""
    try:
        from backtest.run_portfolio import run_portfolio_backtest, save_report

        report = run_portfolio_backtest(
            universe=request.universe,
            start_date=request.start_date,
            end_date=request.end_date,
            initial_capital=request.initial_capital,
            max_positions=request.max_positions,
            interval=request.interval,
        )
        save_report(report)
        _backtest_jobs[job_id] = {"status": "completed", "report": report}
    except Exception as e:
        logger.exception(f"Portfolio backtest job {job_id} failed")
        _backtest_jobs[job_id] = {"status": "failed", "error": str(e)}


@app.post("/api/backtest/portfolio", response_model=BacktestResponse)
def run_portfolio_backtest_endpoint(
    request: PortfolioBacktestRequest,
    background_tasks: BackgroundTasks,
):
    """Run a portfolio-level gap breakout backtest (background job)."""
    job_id = f"portfolio_{request.universe}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    _backtest_jobs[job_id] = {"status": "running"}
    background_tasks.add_task(_run_portfolio_job, job_id, request)

    return BacktestResponse(
        status="accepted",
        message=f"Portfolio backtest started ({request.universe}). Job ID: {job_id}",
        report={"job_id": job_id},
    )


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

@app.get("/api/results")
def list_results():
    """List all saved backtest result files."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(RESULTS_DIR.glob("*.json"), reverse=True)
    return {
        "count": len(files),
        "results": [
            {
                "filename": f.name,
                "size_bytes": f.stat().st_size,
                "modified": datetime.fromtimestamp(f.stat().st_mtime).isoformat(),
            }
            for f in files[:50]  # Cap at 50 most recent
        ],
    }


@app.get("/api/results/{filename}")
def get_result(filename: str):
    """Get a specific backtest result by filename."""
    filepath = RESULTS_DIR / filename
    if not filepath.exists():
        raise HTTPException(status_code=404, detail=f"Result file not found: {filename}")
    if not filepath.suffix == ".json":
        raise HTTPException(status_code=400, detail="Only JSON files supported")

    with open(filepath) as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Expectancy
# ---------------------------------------------------------------------------

class ExpectancyRequest(BaseModel):
    filepath: str = Field(..., description="Path to trade log (JSON or CSV)")


@app.post("/api/expectancy")
def compute_expectancy_endpoint(request: ExpectancyRequest):
    """Compute Mabe-style expectancy metrics from a trade log file."""
    from calculate_expectancy import load_trades, compute_expectancy

    filepath = Path(request.filepath)
    if not filepath.exists():
        raise HTTPException(status_code=404, detail=f"File not found: {filepath}")

    trades = load_trades(filepath)
    metrics = compute_expectancy(trades)
    return metrics


# ---------------------------------------------------------------------------
# Config (read-only)
# ---------------------------------------------------------------------------

@app.get("/api/config")
def get_config():
    """Return current strategy configuration."""
    return load_config()
