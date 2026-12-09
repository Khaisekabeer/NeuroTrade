"""Trade Microservice Router — ACID Execution, Market Data, AI Agents, News & Token Guard.

Can be mounted in backend/server.py (API Gateway) OR run standalone:
  uvicorn services.trade.router:standalone_app --port 8001
"""
from __future__ import annotations
import asyncio
import logging
import time

from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel

from shared.config import SUPPORTED_TIMEFRAMES, TIMEFRAME_PROFILES, cfg
from shared.database import db
from shared import runtime
from services.trade.agents import technical_agent

log = logging.getLogger("service.trade")
router = APIRouter(tags=["trade"])


class TradeRequest(BaseModel):
    action: str
    symbol: str | None = None
    side: str | None = None
    orderType: str = "market"
    notionalUsd: float | None = None
    limitPrice: float | None = None
    stopLoss: float | None = None
    takeProfit: float | None = None
    clientOrderId: str | None = None
    orderId: str | None = None


class SymbolRequest(BaseModel):
    action: str
    symbol: str


class RiskRequest(BaseModel):
    maxRiskPerTrade: float | None = None
    maxTotalExposure: float | None = None
    maxDrawdown: float | None = None
    leverageCap: float | None = None
    product: str | None = None
    marginMode: str | None = None
    leverage: float | None = None


@router.get("/api/status")
async def get_status():
    from services.trade.agents import sentiment_agent
    from services.trade.agents.llm_client import get_llm_stats

    eng_task = runtime.tasks.get("engine")
    running = eng_task is not None and not eng_task.done()
    engine = runtime.engine
    return {
        "engine": {
            "running": running,
            "predictors": len(engine.symbols),
            "sentimentCache": len(sentiment_agent._cache),
        },
        "connected": True,
        "cycle": engine.cycle,
        "equity": runtime.ui_state["portfolio"]["equity"],
        "startedAt": runtime.start_time,
        "mode": "paper" if cfg.paper else "live",
        "liveConfigured": engine.client._has_keys,
        "dataSource": engine.client._data_source,
        "llmProvider": cfg.llm_provider,
        "geminiFallback": bool(cfg.gemini_api_key),
        "llmStats": get_llm_stats(),
        "dbBackend": db.backend_name,
        "timeframe": cfg.timeframe,
        "timeframeProfile": TIMEFRAME_PROFILES.get(cfg.timeframe, TIMEFRAME_PROFILES["5m"]),
        "modelsLoaded": {
            "xgb": engine.ml.xgb is not None,
            "lstm": engine.ml.lstm is not None,
        },
        "safeguards": engine.safeguards_status(),
    }


@router.get("/api/portfolio")
async def get_portfolio():
    return await runtime.engine.refresh_portfolio_ui()


@router.get("/api/decisions")
async def get_decisions(limit: int = 30):
    return runtime.ui_state["decisions"][:limit]


@router.get("/api/trades")
async def get_trades(limit: int = 50):
    return runtime.ui_state["trades"][:limit]


@router.get("/api/agents")
async def get_agents(symbol: str, limit: int = 20):
    return runtime.ui_state["agents"].get(symbol, [])[:limit]


@router.get("/api/orders")
async def get_order_ledger(limit: int = 50):
    return {
        "events": db.list_order_events(limit=limit),
        "pendingOrders": list(runtime.engine.pending_orders.values()),
    }


@router.post("/api/trade")
async def execute_trade(req: TradeRequest):
    engine = runtime.engine

    if req.action == "closeAll":
        closed, errors = 0, []
        for sym in list(engine.positions.keys()):
            try:
                trade = await engine._close(sym, "close-all via UI")
                if trade:
                    engine._upsert_ui_trade(trade)
                closed += 1
            except Exception as e:
                errors.append(str(e))
        await engine.refresh_portfolio_ui()
        return {"ok": True, "closed": closed, "errors": errors}

    if req.action == "close":
        if not req.symbol:
            return {"ok": False, "error": "symbol required"}
        try:
            trade = await engine._close(req.symbol, "Manual close via UI", client_order_id=req.clientOrderId)
            if trade:
                engine._upsert_ui_trade(trade)
            await engine.refresh_portfolio_ui()
            return {"ok": True, "trade": trade}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    if req.action == "modify":
        if not req.symbol:
            return {"ok": False, "error": "symbol required"}
        try:
            pos = await engine.modify_position(req.symbol, stop_loss=req.stopLoss, take_profit=req.takeProfit)
            await engine.refresh_portfolio_ui()
            return {"ok": True, "position": pos}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    if req.action == "cancelOrder":
        if not req.orderId:
            return {"ok": False, "error": "orderId required"}
        cancelled = await engine.cancel_pending_order(req.orderId)
        await engine.refresh_portfolio_ui()
        return {"ok": cancelled}

    if req.action == "open":
        if not req.symbol or not req.side:
            return {"ok": False, "error": "symbol and side required"}
        try:
            decision = {
                "signal": req.side.upper(),
                "confidence": 1.0,
                "rationale": f"Manual {req.orderType.upper()} order by operator",
            }
            df = await engine.client.fetch_ohlcv(req.symbol, limit=50)
            atr = 0.0
            if len(df) >= 15:
                snap = technical_agent.compute(df)
                atr = float(snap["indicators"]["atr"])
            trade = await engine._execute(
                req.symbol,
                decision,
                atr,
                notional_usd=req.notionalUsd,
                order_type=req.orderType,
                limit_price=req.limitPrice,
                custom_sl=req.stopLoss,
                custom_tp=req.takeProfit,
                client_order_id=req.clientOrderId,
            )
            if trade:
                if trade.get("status") != "PENDING":
                    engine._upsert_ui_trade(trade)
                await engine.refresh_portfolio_ui()
                msg = (
                    f"Queued LIMIT {req.side.upper()} {req.symbol}"
                    if trade.get("status") == "PENDING"
                    else f"Filled {req.side.upper()} {req.symbol}"
                )
                return {"ok": True, "message": msg, "trade": trade}
            return {"ok": False, "error": f"Order for {req.symbol} did not execute (check position/margin)."}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    raise HTTPException(status_code=400, detail=f"Invalid action: {req.action}")


@router.get("/api/candles")
async def get_candles(symbol: str, limit: int = 200):
    try:
        df = await runtime.engine.client.fetch_ohlcv(symbol, limit=limit)
        candles = []
        for _, row in df.iterrows():
            ts = row["ts"]
            ts_ms = int(ts.timestamp() * 1000) if hasattr(ts, "timestamp") else int(ts)
            candles.append(
                {
                    "symbol": symbol,
                    "timeframe": cfg.timeframe,
                    "openTime": ts_ms,
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row["volume"]),
                }
            )
        return candles
    except Exception as e:
        log.warning(f"/api/candles error for {symbol}: {e}")
        return []


@router.get("/api/ticks")
async def get_ticks():
    ticks = []
    for sym in list(runtime.engine.symbols):
        try:
            ticker = await runtime.engine.client.fetch_ticker(sym)
            ticks.append(
                {
                    "symbol": sym,
                    "price": ticker["last"],
                    "ts": int(time.time() * 1000),
                    "bid": ticker.get("bid", ticker["last"]),
                    "ask": ticker.get("ask", ticker["last"]),
                    "volume24h": ticker.get("quoteVolume24h", 0),
                    "change24h": ticker.get("percentage", 0),
                }
            )
        except Exception as e:
            log.warning(f"tick failed {sym}: {e}")
    runtime.ui_state["ticks"] = ticks
    return ticks


@router.get("/api/risk")
async def get_risk():
    return runtime.ui_state["risk"]


@router.post("/api/risk")
async def update_risk(req: RiskRequest):
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    runtime.ui_state["risk"].update(updates)
    runtime.engine.apply_risk_settings(runtime.ui_state["risk"])
    runtime.ui_state["risk"]["leverage"] = runtime.engine.leverage
    return runtime.ui_state["risk"]


@router.post("/api/reset")
async def reset_account():
    engine = runtime.engine
    engine.cash = cfg.starting_capital
    engine.positions.clear()
    engine.pending_orders.clear()
    engine.realized_pnl = 0.0
    engine.peak_equity = cfg.starting_capital
    engine.daily_start_equity = cfg.starting_capital
    engine.daily_loss_halted = False
    engine.kill_switch_active = False
    engine.kill_switch_reason = ""
    engine.cycle = 0
    runtime.ui_state["decisions"].clear()
    runtime.ui_state["trades"].clear()
    runtime.ui_state["agents"].clear()
    try:
        db.reset_paper_data()
    except Exception as e:
        log.warning(f"DB reset skipped: {e}")
    await engine.refresh_portfolio_ui()
    return {"ok": True}


@router.post("/api/engine/start")
async def start_engine():
    t = runtime.tasks.get("engine")
    if t and not t.done():
        return {"ok": True, "status": "Engine already running"}
    runtime.tasks["engine"] = asyncio.create_task(runtime.engine.run())
    log.info("Python Engine started via API")
    return {"ok": True, "status": "Engine started"}


@router.post("/api/engine/stop")
async def stop_engine():
    t = runtime.tasks.get("engine")
    if t and not t.done():
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
        log.info("Python Engine stopped via API")
        return {"ok": True, "status": "Engine stopped"}
    return {"ok": True, "status": "Engine not running"}


@router.post("/api/mode")
async def set_mode(req: dict):
    mode = req.get("mode", "paper")
    if mode == "live" and not runtime.engine.client._has_keys:
        return {"ok": False, "error": "Bitget API keys not configured in backend/.env"}
    cfg.paper = mode != "live"
    runtime.engine.paper = cfg.paper
    runtime.engine.client.paper = cfg.paper
    return {"ok": True, "mode": "paper" if cfg.paper else "live"}


@router.post("/api/symbols")
async def update_symbols(req: SymbolRequest):
    engine = runtime.engine
    if req.action == "add":
        if req.symbol not in engine.symbols:
            engine.symbols.append(req.symbol)
            log.info(f"Symbol added: {req.symbol}")
        return {"ok": True, "symbols": engine.symbols, "message": f"{req.symbol} active in agent loop"}
    if req.action == "remove":
        if req.symbol in engine.symbols:
            engine.symbols.remove(req.symbol)
            log.info(f"Symbol removed: {req.symbol}")
            if req.symbol in engine.positions:
                trade = await engine._close(req.symbol, "Symbol removed via UI")
                if trade:
                    engine._upsert_ui_trade(trade)
                await engine.refresh_portfolio_ui()
        return {"ok": True, "symbols": engine.symbols}
    raise HTTPException(status_code=400, detail="Invalid action")


@router.get("/api/symbols")
async def get_symbols():
    symbols_data = []
    for s in list(runtime.engine.symbols):
        try:
            t = await runtime.engine.client.fetch_ticker(s)
            price = t["last"]
            change = t.get("percentage", 0)
            vol = t.get("quoteVolume24h", 0)
        except Exception:
            price, change, vol = 0, 0, 0
        symbols_data.append(
            {
                "symbol": s,
                "name": s.split("/")[0],
                "base": s.split("/")[0],
                "price": price,
                "change24h": change,
                "volume24h": vol,
            }
        )
    return {"symbols": symbols_data}


@router.post("/api/timeframe")
async def update_timeframe(req: dict):
    tf = str(req.get("timeframe", "5m"))
    if tf not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unsupported timeframe: {tf}")
    cfg.timeframe = tf
    prof = TIMEFRAME_PROFILES[tf]
    cfg.cycle_seconds = int(prof["cycle_seconds"])
    cfg.min_hold_seconds = int(prof["min_hold_seconds"])
    runtime.engine.client._ohlcv_cache.clear()
    bundle, matched = runtime.engine.ml._resolve_bundle(tf)
    log.info(
        f"Timeframe switched → {tf} ({prof['style']}) | cycle={cfg.cycle_seconds}s "
        f"min_hold={cfg.min_hold_seconds}s | ML matched={matched}"
    )
    return {
        "ok": True,
        "timeframe": cfg.timeframe,
        "profile": prof,
        "modelMatched": matched,
        "modelTimeframe": bundle.trained_tf if bundle else None,
    }


@router.get("/api/news")
async def get_news(symbol: str, refresh: bool = False, q: str = ""):
    try:
        from services.trade.agents import sentiment_agent

        base = symbol.split("/")[0].upper()
        custom_q = (q or "").strip()
        items = await sentiment_agent.fetch_news_items(
            symbol, limit=25, query=custom_q or None, refresh=refresh
        )
        cache_key = f"{base}:{custom_q.lower()}" if custom_q else base
        cached = sentiment_agent._cache.get(cache_key, {})
        sources = [
            "CoinDesk RSS",
            "CoinTelegraph RSS",
            "Decrypt RSS",
            "CryptoNews RSS",
            "Bitcoin Magazine RSS",
            "CryptoCompare API",
            "Reddit r/CryptoCurrency",
            "Google News RSS",
        ]
        if cfg.searxng_url:
            sources.insert(0, "SearXNG (Open-Source)")
        return {
            "symbol": symbol,
            "query": custom_q,
            "items": items,
            "headlines": [it["title"] for it in items],
            "count": len(items),
            "cachedAt": int(cached.get("ts", 0) * 1000),
            "searxngConfigured": bool(cfg.searxng_url),
            "sources": sources,
        }
    except Exception as e:
        log.warning(f"/api/news error: {e}")
        return {"symbol": symbol, "items": [], "headlines": [], "count": 0, "error": str(e)}


@router.get("/api/llm/config")
async def get_llm_config():
    from services.trade.agents.llm_client import get_llm_stats
    return get_llm_stats()


@router.post("/api/llm/config")
async def update_llm_config(req: dict):
    from services.trade.agents.llm_client import get_llm_stats, reset_daily_usage
    from services.trade.agents import sentiment_agent, orchestrator_agent

    if "costMode" in req:
        mode = str(req["costMode"]).lower().strip()
        if mode not in ("local_only", "eco", "full"):
            raise HTTPException(status_code=400, detail="costMode must be local_only, eco, or full")
        cfg.llm_cost_mode = mode
        sentiment_agent._sentiment_cache.clear()
        orchestrator_agent._orch_cache.clear()
        log.info(f"[llm] Cost mode switched → {mode.upper()}")

    if "dailyCallBudget" in req and req["dailyCallBudget"] is not None:
        cfg.llm_daily_call_budget = max(0, int(req["dailyCallBudget"]))

    if "dailyTokenBudget" in req and req["dailyTokenBudget"] is not None:
        cfg.llm_daily_token_budget = max(0, int(req["dailyTokenBudget"]))

    if "searxngUrl" in req and req["searxngUrl"] is not None:
        u = str(req["searxngUrl"]).strip().rstrip("/")
        if u and not (u.startswith("http://") or u.startswith("https://")):
            raise HTTPException(status_code=400, detail="searxngUrl must start with http:// or https://")
        cfg.searxng_url = u
        sentiment_agent._cache.clear()

    if req.get("resetCounters"):
        reset_daily_usage()

    return {"ok": True, **get_llm_stats()}


@router.get("/api/safeguards")
async def get_safeguards():
    return runtime.engine.safeguards_status()


@router.post("/api/kill-switch")
async def toggle_kill_switch(req: dict):
    active = bool(req.get("active", True))
    close_all = bool(req.get("closeAll", False))
    reason = str(req.get("reason") or "Emergency kill switch via UI").strip()
    if active:
        return await runtime.engine.engage_kill_switch(reason=reason, close_all=close_all)
    return runtime.engine.release_kill_switch()


@router.post("/api/reconcile")
async def trigger_reconcile():
    return await runtime.engine.reconcile_with_exchange()


@router.get("/api/alerts/status")
async def get_alerts_status():
    from shared import alerts
    return alerts.get_alert_status()


@router.post("/api/alerts/config")
async def update_alerts_config(req: dict):
    from shared import alerts
    if "telegramBotToken" in req and req["telegramBotToken"] is not None:
        cfg.telegram_bot_token = str(req["telegramBotToken"]).strip()
    if "telegramChatId" in req and req["telegramChatId"] is not None:
        cfg.telegram_chat_id = str(req["telegramChatId"]).strip()
    if "alertWebhookUrl" in req and req["alertWebhookUrl"] is not None:
        cfg.alert_webhook_url = str(req["alertWebhookUrl"]).strip()
    if "maxDailyLossPct" in req and req["maxDailyLossPct"] is not None:
        cfg.max_daily_loss_pct = max(0.0, min(0.5, float(req["maxDailyLossPct"])))
    return {"ok": True, **alerts.get_alert_status(), "maxDailyLossPct": cfg.max_daily_loss_pct}


@router.post("/api/alerts/test")
async def send_test_alert():
    from shared import alerts
    if not alerts.is_telegram_configured() and not alerts.is_webhook_configured():
        return {
            "ok": False,
            "error": "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (or ALERT_WEBHOOK_URL) first.",
        }
    return await alerts.send_alert(
        "Test Alert Connected",
        f"NeuroTrade operational alerts are live!\nMode: {'PAPER' if cfg.paper else 'LIVE'} | Timeframe: {cfg.timeframe}",
        level="PROFIT",
    )


standalone_app = FastAPI(title="NeuroTrade — Trade Execution Microservice")
standalone_app.include_router(router)
