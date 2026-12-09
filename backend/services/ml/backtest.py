"""Vectorized backtest of the ML (XGBoost + LSTM) + Technical strategy on historical data.

Usage:
  python backtest.py --symbol BTC/USDT --bars 3000
  python backtest.py --symbol BTC/USDT --bars 3000 --plot
"""
from __future__ import annotations
import os as _os, sys as _sys
_BACKEND_ROOT = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
if _BACKEND_ROOT not in _sys.path:
    _sys.path.insert(0, _BACKEND_ROOT)
import argparse
import asyncio

import numpy as np
import pandas as pd
import ta
import torch
import vectorbt as vbt

from services.ml.ml_agent import FEATURE_COLS, MLAgent, SEQ_LEN, WARMUP_BARS, build_features
from shared.config import cfg
from services.ml.lstm_price_model import make_sequences
from services.ml.train import fetch_long_history


def compute_ml_signal_series(df: pd.DataFrame, agent: MLAgent) -> pd.Series:
    """Fast vectorized ML signal series in [-1, 1] across all bars in `df`."""
    feats = build_features(df)
    n = len(feats)
    X = feats[agent.feature_cols].values.astype(np.float32)

    xgb_probs = None
    if agent.xgb is not None:
        raw_p = agent.xgb.predict_proba(X)[:, 1]
        xgb_probs = np.clip(raw_p, 0.02, 0.98)

    lstm_probs = None
    if agent.lstm is not None and n >= agent.seq_len:
        X_norm = X.copy()
        if agent.scaler_mean is not None and agent.scaler_std is not None:
            X_norm = np.clip((X_norm - agent.scaler_mean) / agent.scaler_std, -10.0, 10.0)
        dummy_y = np.zeros(n, dtype=np.float32)
        X_seq, _ = make_sequences(X_norm, dummy_y, seq_len=agent.seq_len)
        preds = []
        with torch.no_grad():
            for i in range(0, len(X_seq), 256):
                batch = torch.tensor(X_seq[i : i + 256], dtype=torch.float32)
                preds.append(agent.lstm(batch).squeeze(-1).numpy())
        pred_raw = np.concatenate(preds, axis=0) * agent.target_std + agent.target_mean
        scale = max(agent.target_std * 2.0, 1e-4)
        seq_probs = 0.5 + np.tanh(pred_raw / scale) * 0.45
        lstm_probs = np.full(n, np.nan, dtype=np.float64)
        lstm_probs[agent.seq_len - 1 :] = seq_probs

    prob_up = np.full(n, 0.5, dtype=np.float64)
    for i in range(WARMUP_BARS, n):
        xp = xgb_probs[i] if xgb_probs is not None else None
        lp = lstm_probs[i] if (lstm_probs is not None and not np.isnan(lstm_probs[i])) else None
        if xp is not None and lp is not None:
            prob_up[i] = 0.55 * xp + 0.45 * lp
        elif xp is not None:
            prob_up[i] = xp
        elif lp is not None:
            prob_up[i] = lp
        else:
            last_ret = float(feats["return_1"].iloc[max(0, i - 2) : i + 1].mean())
            prob_up[i] = 0.5 + np.tanh(last_ret * 50.0) * 0.3

    prob_up = np.clip(prob_up, 0.02, 0.98)
    return pd.Series((prob_up - 0.5) * 2.0, index=df.index, name="ml_signal")


async def run(symbol: str, bars: int, timeframe: str, plot: bool):
    df = await fetch_long_history(symbol, bars=bars, timeframe=timeframe)
    agent = MLAgent()
    ml_sig = compute_ml_signal_series(df, agent)

    close = df["close"].astype(float)
    rsi = ta.momentum.RSIIndicator(close, 14).rsi()
    ema_f = ta.trend.EMAIndicator(close, 12).ema_indicator()
    ema_s = ta.trend.EMAIndicator(close, 26).ema_indicator()
    tech_sig = (
        (rsi - 50) / 50 * 0.35
        + np.tanh((ema_f - ema_s) / close * 100) * 0.65
    ).fillna(0.0).clip(-1.0, 1.0)

    # Combine ML (55%) + Technical (45%)
    score = 0.55 * ml_sig + 0.45 * tech_sig
    score.iloc[:WARMUP_BARS] = 0.0

    entries = score > 0.20
    exits = score < -0.20

    freq_map = {"1m": "1min", "3m": "3min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h", "4h": "4h", "1d": "1D"}
    pf = vbt.Portfolio.from_signals(
        close,
        entries,
        exits,
        init_cash=cfg.starting_capital,
        fees=0.0006,
        freq=freq_map.get(timeframe, "1min"),
    )
    print(f"=== Backtest: {symbol} ({timeframe}, {len(df)} bars) | XGB={agent.xgb is not None} LSTM={agent.lstm is not None} ===")
    print(pf.stats())
    print(f"\nTotal return : {pf.total_return() * 100:.2f}%")
    print(f"Sharpe       : {pf.sharpe_ratio():.2f}")
    print(f"Max drawdown : {pf.max_drawdown() * 100:.2f}%")
    if plot:
        pf.plot().show()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTC/USDT")
    p.add_argument("--bars", type=int, default=3000)
    p.add_argument("--timeframe", default=cfg.timeframe)
    p.add_argument("--plot", action="store_true", help="Open interactive plotly chart")
    args = p.parse_args()
    asyncio.run(run(args.symbol, args.bars, args.timeframe, args.plot))
