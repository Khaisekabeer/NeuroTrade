"""FastAPI Server for the Neuro Trade Python Core.
This is the SOLE backend for the application. The TypeScript dashboard
(port 3000) acts purely as a UI/proxy and forwards all requests here.
All trading logic, AI predictions, and Bitget order execution happen here.
"""
from __future__ import annotations
import asyncio
import logging
import time
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn

from orchestrator import Engine
from config import cfg, log_startup
from agents import technical_agent

log = logging.getLogger("fastapi")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

app = FastAPI(title="Neuro Trade Python Core", version="2.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Shared UI state (written by engine, read by API) ──────────────────────────
ui_state: dict = {
    "portfolio": {
        "cash": cfg.starting_capital,
        "equity": cfg.starting_capital,
        "exposure": 0,
        "openPnl": 0,
        "realizedPnl": 0,
        "dayPnl": 0,
        "dayPnlPct": 0,
        "winRate": 0,
        "positions": [],
    },
    "decisions": [],
    "trades":    [],
    "risk": {
        "maxRiskPerTrade":  cfg.max_risk_per_trade,
        "maxTotalExposure": cfg.max_total_exposure,
        "maxDrawdown":      cfg.max_drawdown,
        "leverageCap":      cfg.leverage_cap,
        "product":          "futures",
        "marginMode":       "isolated",
        "leverage":         10,
    },
    "agents": {},
    "ticks":  [],
}

# ── Engine (single instance, shared ui_state) ─────────────────────────────────
engine = Engine(cfg.symbols, paper=cfg.paper, ui_state=ui_state)
engine_loop_task = None
_start_time = int(time.time() * 1000)


# ── Request models ────────────────────────────────────────────────────────────

class TradeRequest(BaseModel):
    action: str
    symbol: str | None = None
    side:   str | None = None

class SymbolRequest(BaseModel):
    action: str
    symbol: str

class RiskRequest(BaseModel):
    maxRiskPerTrade:  float | None = None
    maxTotalExposure: float | None = None
    maxDrawdown:      float | None = None
    leverageCap:      float | None = None
    product:          str   | None = None
    marginMode:       str   | None = None
    leverage:         float | None = None


# ── Health / Status ───────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    """Docker / load-balancer health check."""
    return {"status": "ok", "ts": int(time.time() * 1000)}

@app.get("/api/status")
async def get_status():
    running = engine_loop_task is not None and not engine_loop_task.done()
    return {
        "engine":          {"running": running, "predictors": len(engine.symbols), "sentimentCache": 0},
        "connected":       True,
        "cycle":           engine.cycle,
        "equity":          ui_state["portfolio"]["equity"],
        "startedAt":       _start_time,
        "mode":            "paper" if cfg.paper else "live",
        "liveConfigured":  bool(cfg.bitget_api_key),
        "dataSource":      "bitget" if engine.client._has_keys else "yfinance",
        "llmProvider":     cfg.llm_provider,
    }


# ── Portfolio ─────────────────────────────────────────────────────────────────

@app.get("/api/portfolio")
async def get_portfolio():
    # Refresh positions list from live engine state
    positions_live = []
    for sym, p in engine.positions.items():
        try:
            t = await engine.client.fetch_ticker(sym)
            px = t["last"]
        except Exception:
            px = p["entry"]
        mult = 1 if p["side"] == "LONG" else -1
        upnl = (px - p["entry"]) * p["size"] * mult
        positions_live.append({
            "symbol":     sym,
            "side":       p["side"],
            "size":       p["size"],
            "entryPrice": p["entry"],
            "stopLoss":   p.get("sl", 0),
            "takeProfit": p.get("tp", 0),
            "unrealized": upnl,
        })
    ui_state["portfolio"]["positions"] = positions_live
    return ui_state["portfolio"]


# ── Decisions / Trades / Agents ───────────────────────────────────────────────

@app.get("/api/decisions")
async def get_decisions(limit: int = 30):
    return ui_state["decisions"][:limit]

@app.get("/api/trades")
async def get_trades(limit: int = 50):
    return ui_state["trades"][:limit]

@app.get("/api/agents")
async def get_agents(symbol: str, limit: int = 20):
    return ui_state["agents"].get(symbol, [])[:limit]


# ── ML ────────────────────────────────────────────────────────────────────────

@app.get("/api/ml")
async def get_ml(symbol: str):
    try:
        df = await engine.client.fetch_ohlcv(symbol, limit=100)
        if len(df) < 30:
            return {"probUp": 0.5, "expectedReturn": 0, "confidence": 0,
                    "trainedSteps": 0, "features": None}
        return engine.ml.predict(df)
    except Exception as e:
        log.warning(f"/api/ml error: {e}")
        return {"probUp": 0.5, "expectedReturn": 0, "confidence": 0,
                "trainedSteps": 0, "features": None, "error": str(e)}


# ── Candles / Ticks ───────────────────────────────────────────────────────────

@app.get("/api/candles")
async def get_candles(symbol: str, limit: int = 200):
    try:
        df = await engine.client.fetch_ohlcv(symbol, limit=limit)
        candles = []
        for _, row in df.iterrows():
            ts = row["ts"]
            if hasattr(ts, "timestamp"):
                ts_ms = int(ts.timestamp() * 1000)
            else:
                ts_ms = int(ts)
            candles.append({
                "symbol":    symbol,
                "timeframe": cfg.timeframe,
                "openTime":  ts_ms,
                "open":      float(row["open"]),
                "high":      float(row["high"]),
                "low":       float(row["low"]),
                "close":     float(row["close"]),
                "volume":    float(row["volume"]),
            })
        return candles
    except Exception as e:
        log.warning(f"/api/candles error for {symbol}: {e}")
        return []

@app.get("/api/ticks")
async def get_ticks():
    ticks = []
    for sym in engine.symbols:
        try:
            ticker = await engine.client.fetch_ticker(sym)
            ticks.append({
                "symbol":     sym,
                "price":      ticker["last"],
                "ts":         int(time.time() * 1000),
                "bid":        ticker.get("bid", ticker["last"]),
                "ask":        ticker.get("ask", ticker["last"]),
                "volume24h":  ticker.get("quoteVolume24h", 0),
                "change24h":  ticker.get("percentage", 0),
            })
        except Exception as e:
            log.warning(f"tick failed {sym}: {e}")
    ui_state["ticks"] = ticks
    return ticks


# ── Risk ──────────────────────────────────────────────────────────────────────

@app.get("/api/risk")
async def get_risk():
    return ui_state["risk"]

@app.post("/api/risk")
async def update_risk(req: RiskRequest):
    for k, v in req.dict().items():
        if v is not None:
            ui_state["risk"][k] = v
    return ui_state["risk"]


# ── Bitget proxy ──────────────────────────────────────────────────────────────

@app.get("/api/bitget")
async def bitget_proxy(
    action: str,
    product: str = "spot",
    symbol: str | None = None,
    symbols: str | None = None,
    leverage: str | None = None,
    marginMode: str | None = None,
):
    try:
        if action == "status":
            return {
                "connected":       engine.client._has_keys,
                "host":            "api.bitget.com",
                "publicApi":       True,
                "authenticatedApi": engine.client._has_keys,
                "dataSource":      "bitget" if engine.client._has_keys else "yfinance",
            }
        if action == "tickers":
            syms = symbols.split(",") if symbols else []
            tickers = []
            for s in syms:
                normalized = s if "/" in s else s.replace("USDT", "/USDT")
                try:
                    t = await engine.client.fetch_ticker(normalized)
                    tickers.append({
                        "symbol":       s,
                        "lastPr":       str(t["last"]),
                        "open24h":      str(t.get("open", 0)),
                        "high24h":      str(t.get("high", 0)),
                        "low24h":       str(t.get("low", 0)),
                        "change24h":    str(t.get("percentage", 0)),
                        "quoteVolume24h": str(t.get("quoteVolume24h", 0)),
                    })
                except Exception as e:
                    log.warning(f"ticker failed for {s}: {e}")
            return {"live": True, "data": tickers}
        if action == "balance":
            bal = await engine.client.fetch_balance()
            if isinstance(bal, dict) and "USDT" in bal:
                assets = [{"coin": "USDT", "available": bal["USDT"]["free"],
                           "frozen": bal["USDT"]["used"], "total": bal["USDT"]["total"]}]
            else:
                assets = [{"coin": c, "available": float(v.get("free", 0)),
                           "frozen": float(v.get("used", 0)), "total": float(v.get("total", 0))}
                          for c, v in bal.items() if isinstance(v, dict) and float(v.get("total", 0)) > 0]
            return {"live": True, "configured": engine.client._has_keys, "assets": assets}
        if action == "positions":
            positions = await engine.client.fetch_positions()
            return {"live": True, "configured": engine.client._has_keys, "data": {"data": positions}}
        return {"error": "unknown action"}
    except Exception as e:
        log.warning(f"/api/bitget error: {e}")
        return {"live": False, "error": str(e)}


# ── Manual trade ──────────────────────────────────────────────────────────────

@app.post("/api/trade")
async def execute_trade(req: TradeRequest):
    if req.action == "closeAll":
        closed, errors = 0, []
        for sym in list(engine.positions.keys()):
            try:
                trade = await engine._close(sym, "close-all via UI")
                if trade:
                    ui_state.setdefault("trades", []).insert(0, trade)
                closed += 1
            except Exception as e:
                errors.append(str(e))
        return {"ok": True, "closed": closed, "errors": errors}
    if req.action == "close":
        if not req.symbol:
            raise HTTPException(status_code=400, detail="symbol required")
        trade = await engine._close(req.symbol, "Manual close via UI")
        if trade:
            ui_state.setdefault("trades", []).insert(0, trade)
        return {"ok": True, "trade": trade}
    if req.action == "open":
        if not req.symbol or not req.side:
            raise HTTPException(status_code=400, detail="symbol and side required")
        decision = {"signal": req.side.upper(), "confidence": 1.0, "rationale": "Manual override by operator"}
        df = await engine.client.fetch_ohlcv(req.symbol, limit=50)
        if len(df) < 30:
            raise HTTPException(status_code=400, detail="Insufficient candle data")
        snap = technical_agent.compute(df)
        atr  = snap["indicators"]["atr"]
        trade = await engine._execute(req.symbol, decision, atr)
        return {"ok": True, "message": f"Opened {req.side.upper()} {req.symbol}", "trade": trade}
    raise HTTPException(status_code=400, detail=f"Invalid action: {req.action}")


# ── Reset ─────────────────────────────────────────────────────────────────────

@app.post("/api/reset")
async def reset_account():
    engine.cash          = cfg.starting_capital
    engine.positions.clear()
    engine.realized_pnl  = 0.0
    engine.peak_equity   = cfg.starting_capital
    engine.cycle         = 0
    ui_state["decisions"].clear()
    ui_state["trades"].clear()
    ui_state["agents"].clear()
    ui_state["portfolio"] = {
        "cash": cfg.starting_capital, "equity": cfg.starting_capital,
        "exposure": 0, "openPnl": 0, "realizedPnl": 0,
        "dayPnl": 0, "dayPnlPct": 0, "winRate": 0, "positions": [],
    }
    return {"ok": True}


# ── Engine control ────────────────────────────────────────────────────────────

@app.post("/api/engine/start")
async def start_engine():
    global engine_loop_task
    if engine_loop_task and not engine_loop_task.done():
        return {"status": "Engine already running"}
    engine_loop_task = asyncio.create_task(engine.run())
    log.info("Python Engine started via API")
    return {"status": "Engine started"}

@app.post("/api/engine/stop")
async def stop_engine():
    global engine_loop_task
    if engine_loop_task and not engine_loop_task.done():
        engine_loop_task.cancel()
        try:
            await engine_loop_task
        except asyncio.CancelledError:
            pass
        log.info("Python Engine stopped via API")
        return {"status": "Engine stopped"}
    return {"status": "Engine not running"}

@app.post("/api/mode")
async def set_mode(req: dict):
    mode = req.get("mode", "paper")
    cfg.paper = mode != "live"
    engine.paper = cfg.paper
    return {"ok": True, "mode": "paper" if cfg.paper else "live"}


# ── Symbols ───────────────────────────────────────────────────────────────────

@app.post("/api/symbols")
async def update_symbols(req: SymbolRequest):
    if req.action == "add":
        if req.symbol not in engine.symbols:
            engine.symbols.append(req.symbol)
            log.info(f"Symbol added: {req.symbol}")
        return {"ok": True, "symbols": engine.symbols}
    elif req.action == "remove":
        if req.symbol in engine.symbols:
            engine.symbols.remove(req.symbol)
            log.info(f"Symbol removed: {req.symbol}")
            if req.symbol in engine.positions:
                await engine._close(req.symbol, "Symbol removed via UI")
        return {"ok": True, "symbols": engine.symbols}
    raise HTTPException(status_code=400, detail="Invalid action")

@app.get("/api/symbols")
async def get_symbols():
    symbols_data = []
    for s in engine.symbols:
        try:
            t = await engine.client.fetch_ticker(s)
            price  = t["last"]
            change = t.get("percentage", 0)
            vol    = t.get("quoteVolume24h", 0)
        except Exception:
            price, change, vol = 0, 0, 0
        symbols_data.append({
            "symbol":   s,
            "name":     s.split("/")[0],
            "base":     s.split("/")[0],
            "price":    price,
            "change24h": change,
            "volume24h": vol,
        })
    return {"symbols": symbols_data}

@app.post("/api/timeframe")
async def update_timeframe(req: dict):
    tf = req.get("timeframe", "1m")
    cfg.timeframe = tf
    return {"ok": True, "timeframe": cfg.timeframe}

@app.get("/api/debug")
async def get_debug():
    return {
        "entries":         [],
        "total":           0,
        "bitgetConfigured": engine.client._has_keys,
        "bitgetDemo":       cfg.demo,
        "dataSource":      "bitget" if engine.client._has_keys else "yfinance",
        "llmProvider":     cfg.llm_provider,
    }


# ── News / Sentiment Headlines ───────────────────────────────────────────────

@app.get("/api/news")
async def get_news(symbol: str, refresh: bool = False):
    """Return the latest scraped news headlines for a symbol.
    Pass ?refresh=true to force a re-scrape bypassing the cache.
    """
    try:
        from agents import sentiment_agent
        if refresh:
            base = symbol.split("/")[0].upper()
            sentiment_agent._cache.pop(base, None)
        headlines = await sentiment_agent.fetch_headlines(symbol)
        # Also return the cached sentiment score if available
        base = symbol.split("/")[0].upper()
        cached = sentiment_agent._cache.get(base, {})
        return {
            "symbol":    symbol,
            "headlines": headlines,
            "count":     len(headlines),
            "cachedAt":  int(cached.get("ts", 0) * 1000),
            "sources":   [
                "CoinDesk RSS", "CoinTelegraph RSS", "Decrypt RSS",
                "CryptoNews RSS", "Bitcoin Magazine RSS",
                "CryptoCompare API", "Reddit r/CryptoCurrency", "Google News RSS",
            ],
        }
    except Exception as e:
        log.warning(f"/api/news error: {e}")
        return {"symbol": symbol, "headlines": [], "count": 0, "error": str(e)}


@app.get("/api/ollama/status")
async def get_ollama_status():
    """Check if local Ollama is reachable and llama3 is available."""
    import aiohttp as _aio
    try:
        async with _aio.ClientSession() as s:
            async with s.get(
                f"{cfg.ollama_url}/api/tags",
                timeout=_aio.ClientTimeout(total=4),
            ) as resp:
                if resp.status != 200:
                    return {"running": False, "error": f"HTTP {resp.status}"}
                data = await resp.json()
                models = [m["name"] for m in data.get("models", [])]
                return {
                    "running":       True,
                    "url":           cfg.ollama_url,
                    "activeModel":   cfg.ollama_model,
                    "models":        models,
                    "modelAvailable": any(cfg.ollama_model in m for m in models),
                }
    except Exception as e:
        return {
            "running": False,
            "url":     cfg.ollama_url,
            "error":   str(e),
            "hint":    "Run: ollama serve",
        }


# ── Background Tasks ──────────────────────────────────────────────────────────

async def news_refresh_loop():
    """Keep the news cache warm in the background."""
    from agents import sentiment_agent
    while True:
        try:
            for symbol in engine.symbols:
                base = symbol.split("/")[0].upper()
                sentiment_agent._cache.pop(base, None)
                await sentiment_agent.fetch_headlines(symbol)
                await asyncio.sleep(5)  # Stagger requests
        except Exception as e:
            log.warning(f"Background news refresh error: {e}")
        await asyncio.sleep(cfg.news_refresh_interval)

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(news_refresh_loop())


# ── Shutdown ──────────────────────────────────────────────────────────────────

@app.on_event("shutdown")
async def shutdown_event():
    global engine_loop_task
    if engine_loop_task and not engine_loop_task.done():
        engine_loop_task.cancel()
    await engine.client.close()


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    log_startup()
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
