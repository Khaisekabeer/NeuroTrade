"""Shared runtime container for the NeuroTrade Gateway & domain microservices."""
from __future__ import annotations
import asyncio
import time

from shared.config import cfg
from services.trade.engine import Engine

start_time: int = int(time.time() * 1000)

ui_state: dict = {
    "portfolio": {
        "cash": cfg.starting_capital,
        "usedMargin": 0.0,
        "availableMargin": cfg.starting_capital,
        "equity": cfg.starting_capital,
        "exposure": 0.0,
        "openPnl": 0.0,
        "realizedPnl": 0.0,
        "dayPnl": 0.0,
        "dayPnlPct": 0.0,
        "winRate": 0.0,
        "positions": [],
        "pendingOrders": [],
        "startedAt": start_time,
        "peakEquity": cfg.starting_capital,
        "drawdown": 0.0,
        "cycle": 0,
        "connected": True,
    },
    "decisions": [],
    "trades": [],
    "risk": {
        "maxRiskPerTrade": cfg.max_risk_per_trade,
        "maxTotalExposure": cfg.max_total_exposure,
        "maxDrawdown": cfg.max_drawdown,
        "leverageCap": cfg.leverage_cap,
        "product": "futures",
        "marginMode": "isolated",
        "leverage": 3,
    },
    "agents": {},
    "ticks": [],
}

engine = Engine(cfg.symbols, paper=cfg.paper, ui_state=ui_state)
engine.apply_risk_settings(ui_state["risk"])

tasks: dict[str, asyncio.Task | None] = {
    "engine": None,
    "news": None,
    "train": None,
}

train_job_state: dict = {
    "running": False,
    "timeframe": None,
    "status": "idle",
    "lastResult": None,
    "error": None,
}
