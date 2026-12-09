"""Settings & Docs Microservice Router — Encrypted Connections, Bitget Diagnostics, DB & Playbook.

Standalone deployment:
  uvicorn services.settings.router:standalone_app --port 8005
"""
from __future__ import annotations
import logging

from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel

from shared.config import cfg
from shared.database import db
from shared import runtime
from services.settings import docs_guide

log = logging.getLogger("service.settings")
router = APIRouter(tags=["settings"])


class ConnectionRequest(BaseModel):
    exchange_code: str
    label: str
    environment: str = "paper"
    api_key: str = ""
    api_secret: str = ""
    passphrase: str = ""
    activate: bool = True


@router.get("/api/db/status")
async def get_db_status():
    return db.status()


@router.get("/api/connections")
async def get_connections():
    return {
        "exchanges": db.list_exchanges(),
        "credentials": db.list_credentials(),
        "db": db.status(),
    }


@router.post("/api/connections")
async def create_connection(req: ConnectionRequest):
    saved = db.save_credential(
        exchange_code=req.exchange_code,
        label=req.label or f"{req.exchange_code.upper()} ({req.environment})",
        environment=req.environment,
        api_key=req.api_key,
        api_secret=req.api_secret,
        passphrase=req.passphrase,
        activate=req.activate,
    )
    return {"ok": True, "credential": saved}


@router.post("/api/connections/{cred_id}/activate")
async def activate_connection(cred_id: str):
    row = db.activate_credential(cred_id)
    if not row:
        raise HTTPException(status_code=404, detail="Credential not found")
    return {"ok": True, "id": cred_id, "exchange_code": row["exchange_code"]}


@router.delete("/api/connections/{cred_id}")
async def delete_connection(cred_id: str):
    db.delete_credential(cred_id)
    return {"ok": True}


@router.get("/api/docs")
async def get_docs():
    return docs_guide.read_docs()


@router.post("/api/docs")
async def save_docs(req: dict):
    try:
        return docs_guide.write_docs(str(req.get("content", "")))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/api/docs/reset")
async def reset_docs_endpoint():
    return docs_guide.reset_docs()


@router.get("/api/debug")
async def get_debug():
    entries = list(runtime.engine.client.api_log)
    return {
        "entries": entries,
        "total": len(entries),
        "bitgetConfigured": runtime.engine.client._has_keys,
        "bitgetDemo": cfg.demo,
        "dataSource": runtime.engine.client._data_source,
        "llmProvider": cfg.llm_provider,
        "geminiFallback": bool(cfg.gemini_api_key),
    }


@router.delete("/api/debug")
async def clear_debug():
    runtime.engine.client.api_log.clear()
    return {"ok": True}


@router.get("/api/bitget")
async def bitget_proxy(
    action: str,
    product: str = "spot",
    symbol: str | None = None,
    symbols: str | None = None,
    leverage: str | None = None,
    marginMode: str | None = None,
):
    client = runtime.engine.client
    try:
        if action == "status":
            has_keys = client._has_keys
            mode_label = "PAPER" if cfg.paper else "LIVE"
            msg = (
                f"Authenticated Bitget API connected ({mode_label} mode)."
                if has_keys
                else f"Public Bitget market feed active ({client._data_source}) · {mode_label} trading mode (no API keys required)."
            )
            return {
                "connected": has_keys,
                "host": "api.bitget.com",
                "publicApi": True,
                "authenticatedApi": has_keys,
                "dataSource": client._data_source,
                "message": msg,
            }
        if action == "tickers":
            syms = [s for s in (symbols.split(",") if symbols else []) if s]
            tickers = []
            for s in syms:
                normalized = s if "/" in s else s.replace("USDT", "/USDT")
                try:
                    t = await client.fetch_ticker(normalized)
                    tickers.append(
                        {
                            "symbol": s,
                            "lastPr": str(t["last"]),
                            "open24h": str(t.get("open", 0)),
                            "high24h": str(t.get("high", 0)),
                            "low24h": str(t.get("low", 0)),
                            "change24h": str(t.get("percentage", 0)),
                            "quoteVolume24h": str(t.get("quoteVolume24h", 0)),
                        }
                    )
                except Exception as e:
                    log.warning(f"ticker failed for {s}: {e}")
            return {"live": True, "data": tickers}
        if action == "balance":
            bal = await client.fetch_balance()
            if isinstance(bal, dict) and "USDT" in bal:
                assets = [
                    {
                        "coin": "USDT",
                        "available": bal["USDT"]["free"],
                        "frozen": bal["USDT"]["used"],
                        "total": bal["USDT"]["total"],
                    }
                ]
            else:
                assets = [
                    {
                        "coin": c,
                        "available": float(v.get("free", 0)),
                        "frozen": float(v.get("used", 0)),
                        "total": float(v.get("total", 0)),
                    }
                    for c, v in bal.items()
                    if isinstance(v, dict) and float(v.get("total", 0)) > 0
                ]
            return {"live": True, "configured": client._has_keys, "assets": assets}
        if action == "positions":
            positions = await client.fetch_positions()
            return {"live": True, "configured": client._has_keys, "data": {"data": positions}}
        return {"error": "unknown action"}
    except Exception as e:
        log.warning(f"/api/bitget error: {e}")
        return {"live": False, "error": str(e)}


@router.get("/api/ollama/status")
async def get_ollama_status():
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
                cfg_base = cfg.ollama_model.split(":")[0].lower()
                matched = next(
                    (
                        m
                        for m in models
                        if m.lower() == cfg.ollama_model.lower()
                        or m.lower().startswith(f"{cfg_base}:")
                        or m.lower().startswith(cfg_base)
                    ),
                    models[0] if models else None,
                )
                return {
                    "running": True,
                    "url": cfg.ollama_url,
                    "configuredModel": cfg.ollama_model,
                    "activeModel": matched or cfg.ollama_model,
                    "models": models,
                    "modelAvailable": matched is not None,
                    "supportsToolCalling": matched is not None,
                }
    except Exception as e:
        return {
            "running": False,
            "url": cfg.ollama_url,
            "error": str(e),
            "hint": "Run: ollama serve",
        }


standalone_app = FastAPI(title="NeuroTrade — Settings & Docs Microservice")
standalone_app.include_router(router)
