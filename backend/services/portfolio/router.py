"""Portfolio Optimizer Microservice Router — Dynamic Universal Multi-Asset Allocation.

Standalone deployment:
  uvicorn services.portfolio.router:standalone_app --port 8003
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel

from shared.database import db
from services.portfolio import optimizer

log = logging.getLogger("service.portfolio")
router = APIRouter(tags=["portfolio"])


class OptimizeRequest(BaseModel):
    symbols: list[str]
    method: str = "markowitz_shrunk"
    period: str = "1y"
    capital: float = 100_000.0
    max_weight: float = 0.45
    min_weight: float = 0.0
    risk_free_rate: float | None = None
    benchmark: str | None = None
    source: str = "auto"


@router.get("/api/portfolio/presets")
async def get_portfolio_presets(source: str = "auto", refresh: bool = False):
    """Return dynamically discovered live baskets, tickers, sources, and optimization history."""
    universe = await optimizer.discover_universe(source=source, refresh=refresh)
    return {
        **universe,
        "history": db.list_optimizations(limit=8),
    }


@router.get("/api/portfolio/sources")
async def get_portfolio_sources():
    """Return all available live market data sources (Yahoo Finance + configured/added exchanges)."""
    return optimizer.get_available_sources()


@router.get("/api/portfolio/search")
async def search_portfolio_symbols(q: str = "", source: str = "auto", limit: int = 20):
    """Live symbol search across Yahoo Finance and/or configured/added CCXT exchanges."""
    return await optimizer.search_symbols(query=q, source=source, limit=limit)


@router.post("/api/portfolio/optimize")
async def run_portfolio_optimization(req: OptimizeRequest):
    try:
        result = await optimizer.optimize_portfolio(
            symbols=req.symbols,
            method=req.method,
            period=req.period,
            capital=req.capital,
            max_weight=req.max_weight,
            min_weight=req.min_weight,
            risk_free_rate=req.risk_free_rate,
            benchmark=req.benchmark,
            source=req.source,
        )
        opt_id = db.save_optimization(result)
        result["id"] = opt_id
        result["ok"] = True
        return result
    except Exception as e:
        log.warning(f"/api/portfolio/optimize error: {e}")
        return {"ok": False, "error": str(e)}


standalone_app = FastAPI(title="NeuroTrade — Portfolio Optimizer Microservice")
standalone_app.include_router(router)
