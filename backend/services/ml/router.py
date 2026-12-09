"""ML Microservice Router — Multi-Timeframe Inference, TreeSHAP/LSTM Attribution & Training.

Standalone deployment:
  uvicorn services.ml.router:standalone_app --port 8002
"""
from __future__ import annotations
import asyncio
import logging
import time

from fastapi import APIRouter, FastAPI

from shared.config import SUPPORTED_TIMEFRAMES, TIMEFRAME_PROFILES, cfg
from shared.timeseries_store import ts_store
from shared import runtime

log = logging.getLogger("service.ml")
router = APIRouter(tags=["ml"])


@router.get("/api/ml")
async def get_ml(symbol: str):
    engine = runtime.engine
    try:
        df = await engine.client.fetch_ohlcv(symbol, limit=150)
        if len(df) < 30:
            return {
                "probUp": 0.5,
                "expectedReturn": 0.0,
                "signal": 0.0,
                "confidence": 0.0,
                "trainedSteps": int(engine.ml.metadata.get("train_bars", 0)),
                "mode": "insufficient_data",
                "modelsLoaded": {"xgb": engine.ml.xgb is not None, "lstm": engine.ml.lstm is not None},
                "features": None,
            }
        return engine.ml.predict(df, timeframe=cfg.timeframe)
    except Exception as e:
        log.warning(f"/api/ml error: {e}")
        return {
            "probUp": 0.5,
            "expectedReturn": 0.0,
            "signal": 0.0,
            "confidence": 0.0,
            "trainedSteps": int(engine.ml.metadata.get("train_bars", 0)),
            "mode": "error",
            "modelsLoaded": {"xgb": engine.ml.xgb is not None, "lstm": engine.ml.lstm is not None},
            "features": None,
            "error": str(e),
        }


@router.post("/api/ml/reload")
async def reload_ml():
    engine = runtime.engine
    engine.ml.reload()
    return {
        "ok": True,
        "modelsLoaded": {"xgb": engine.ml.xgb is not None, "lstm": engine.ml.lstm is not None},
        "metadata": engine.ml.metadata,
    }


@router.get("/api/ml/meta")
async def get_ml_meta():
    engine = runtime.engine
    return {
        "activeTimeframe": cfg.timeframe,
        "supportedTimeframes": SUPPORTED_TIMEFRAMES,
        "timeframeProfiles": TIMEFRAME_PROFILES,
        "modelsLoaded": {"xgb": engine.ml.xgb is not None, "lstm": engine.ml.lstm is not None},
        "featureCols": engine.ml.feature_cols,
        "seqLen": engine.ml.seq_len,
        "metadata": engine.ml.metadata,
        "timeframeMatrix": engine.ml.timeframe_matrix(),
        "timeseries": ts_store.stats(),
        "trainingJob": runtime.train_job_state,
    }


@router.post("/api/ml/train")
async def trigger_ml_train(req: dict):
    t_task = runtime.tasks.get("train")
    if t_task and not t_task.done():
        return {"ok": False, "error": f"Training already running for {runtime.train_job_state.get('timeframe')}"}

    tf = str(req.get("timeframe", cfg.timeframe))
    bars = int(req.get("bars", 2500))
    epochs = int(req.get("epochs", 45))
    tfs = list(SUPPORTED_TIMEFRAMES) if tf == "all" else [tf]
    for t in tfs:
        if t not in SUPPORTED_TIMEFRAMES:
            return {"ok": False, "error": f"Unsupported timeframe: {t}"}

    runtime.train_job_state = {
        "running": True,
        "timeframe": tf,
        "status": f"Training {', '.join(tfs)} ({bars} bars, {epochs} epochs)...",
        "startedAt": int(time.time() * 1000),
        "lastResult": None,
        "error": None,
    }

    async def _run_job():
        try:
            from services.ml import train as _train

            res = await _train.train_many(
                symbols=list(runtime.engine.symbols),
                timeframes=tfs,
                bars=bars,
                epochs=epochs,
                source="auto",
                model_dir=cfg.model_dir,
            )
            runtime.engine.ml.reload()
            runtime.train_job_state = {
                "running": False,
                "timeframe": tf,
                "status": f"Completed training for {', '.join(res.keys())}",
                "finishedAt": int(time.time() * 1000),
                "lastResult": {k: v.get("ensemble") for k, v in res.items()},
                "error": None,
            }
        except Exception as e:
            log.exception(f"Background ML training failed: {e}")
            runtime.train_job_state = {
                "running": False,
                "timeframe": tf,
                "status": "failed",
                "error": str(e),
                "lastResult": None,
            }

    runtime.tasks["train"] = asyncio.create_task(_run_job())
    return {"ok": True, "trainingJob": runtime.train_job_state}


standalone_app = FastAPI(title="NeuroTrade — ML Lab Microservice")
standalone_app.include_router(router)
