"""Strategy Studio Microservice Router — Sandboxed Python Backtester & Registry.

Standalone deployment:
  uvicorn services.strategies.router:standalone_app --port 8004
"""
from __future__ import annotations

from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel

from shared.database import db
from services.strategies import studio

router = APIRouter(tags=["strategies"])


class StrategySaveRequest(BaseModel):
    id: str | None = None
    name: str
    description: str = ""
    code_python: str
    symbol: str = "BTC-USD"
    timeframe: str = "1d"
    is_active: bool = False
    last_sharpe: float | None = None
    last_return_pct: float | None = None
    last_max_dd_pct: float | None = None
    last_trades: int | None = None


class StrategyBacktestRequest(BaseModel):
    code_python: str
    symbol: str = "BTC-USD"
    timeframe: str = "1d"
    period: str = "1y"
    capital: float = 100_000.0
    fee_bps: float = 6.0
    allow_short: bool = True


@router.get("/api/strategies")
async def list_strategies():
    return {"strategies": db.list_strategies()}


@router.post("/api/strategies")
async def save_strategy(req: StrategySaveRequest):
    ok, err = studio.validate_strategy_code(req.code_python)
    if not ok:
        return {"ok": False, "error": err}
    saved = db.save_strategy(req.model_dump())
    return {"ok": True, "strategy": saved}


@router.post("/api/strategies/backtest")
async def run_strategy_backtest(req: StrategyBacktestRequest):
    try:
        return await studio.backtest_strategy(
            code=req.code_python,
            symbol=req.symbol,
            timeframe=req.timeframe,
            period=req.period,
            capital=req.capital,
            fee_bps=req.fee_bps,
            allow_short=req.allow_short,
        )
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.post("/api/strategies/{strat_id}/toggle")
async def toggle_strategy(strat_id: str, req: dict):
    active = bool(req.get("active", False))
    updated = db.toggle_strategy(strat_id, active)
    if not updated:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return {"ok": True, "strategy": updated}


@router.delete("/api/strategies/{strat_id}")
async def delete_strategy(strat_id: str):
    db.delete_strategy(strat_id)
    return {"ok": True}


standalone_app = FastAPI(title="NeuroTrade — Strategy Studio Microservice")
standalone_app.include_router(router)
