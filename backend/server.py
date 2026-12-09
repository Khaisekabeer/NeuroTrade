"""NeuroTrade API Gateway — Thin Composition Layer over 5 Independent Domain Microservices.

Domain Microservices Mounted:
  1. services.trade      — ACID Execution, Bitget Exchange, 5-Agent Tool-Calling Brain, News & Token Guard
  2. services.ml         — Multi-Timeframe XGBoost + PyTorch LSTM, TreeSHAP, Layer Attribution & Training
  3. services.portfolio  — Multi-Asset Portfolio Optimizer (NSE, US Equities, ETFs, Crypto)
  4. services.strategies — AST-Sandboxed Python Strategy Studio & Fee-Adjusted Backtester
  5. services.settings   — Encrypted Exchange Connections, DB Status, Diagnostics & Editable Docs

Each microservice also exposes its own `standalone_app` for horizontal Docker/K8s scaling.
"""
from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
import logging
import os
import sys
import time

# Ensure backend/ is always importable regardless of working directory
_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

from shared.config import cfg, log_startup
from shared import runtime
from services.trade.router import router as trade_router
from services.ml.router import router as ml_router
from services.portfolio.router import router as portfolio_router
from services.strategies.router import router as strategies_router
from services.settings.router import router as settings_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("gateway")


async def _news_refresh_loop():
    """Keep the open-source news cache warm in the background."""
    from services.trade.agents import sentiment_agent

    while True:
        try:
            for symbol in list(runtime.engine.symbols):
                await sentiment_agent.fetch_news_items(symbol, refresh=True)
                await asyncio.sleep(5)
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.warning(f"Background news refresh error: {e}")
        await asyncio.sleep(cfg.news_refresh_interval)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    runtime.tasks["news"] = asyncio.create_task(_news_refresh_loop())
    if cfg.paper and (runtime.tasks["engine"] is None or runtime.tasks["engine"].done()):
        runtime.tasks["engine"] = asyncio.create_task(runtime.engine.run())
        log.info("Auto-started NeuroTrade Trade Service in PAPER mode")
    try:
        yield
    finally:
        for key in ("engine", "news", "train"):
            t = runtime.tasks.get(key)
            if t and not t.done():
                t.cancel()
        await runtime.engine.client.close()


app = FastAPI(
    title="NeuroTrade API Gateway",
    version="2.3.0",
    description="Modular Microservice Gateway for Trade, ML Lab, Portfolio, Strategies & Settings",
    lifespan=lifespan,
)

# Only these web origins may call the API from a browser. Never "*" with credentials.
# Production: ALLOWED_ORIGINS=https://your-domain.com (comma-separated for several).
_ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if o.strip() and o.strip() != "*"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-API-Token"],
)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "ts": int(time.time() * 1000),
        "services": ["trade", "ml", "portfolio", "strategies", "settings"],
    }


# Mount all 5 independent domain microservice routers
app.include_router(trade_router)
app.include_router(ml_router)
app.include_router(portfolio_router)
app.include_router(strategies_router)
app.include_router(settings_router)


if __name__ == "__main__":
    log_startup()
    # 127.0.0.1 = reachable only from this machine. Docker overrides via its own CMD.
    uvicorn.run(app, host=os.getenv("API_HOST", "127.0.0.1"), port=8000, log_level="info")
