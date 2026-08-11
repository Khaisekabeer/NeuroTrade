"""ML Agent — LSTM (sequence) + XGBoost (tabular) ensemble for next-bar forecast.

Architecture:
  - XGBoost: classifies next-bar direction (P(up)) from tabular features
  - LSTM: regresses next-bar return from 32-bar feature sequence
  - Ensemble: weighted combination with calibrated confidence

Falls back gracefully when models are not trained yet (online mode).
"""
from __future__ import annotations
import logging
import os
import numpy as np
import pandas as pd
import ta
from config import cfg

log = logging.getLogger("ml_agent")

# Feature count — must match model input_size
N_FEATURES = 9


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Build a 9-feature matrix from OHLCV data.

    Features:
        return_1, return_3, return_6  — momentum
        rsi, macd_hist, ema_cross     — trend
        boll_pct_b                    — mean reversion
        atr_pct                       — volatility
        vol_norm                      — volume anomaly
    """
    close, high, low, vol = df["close"], df["high"], df["low"], df["volume"]
    f = pd.DataFrame(index=df.index)

    # Momentum
    f["return_1"] = close.pct_change(1)
    f["return_3"] = close.pct_change(3)
    f["return_6"] = close.pct_change(6)

    # Trend
    f["rsi"] = ta.momentum.RSIIndicator(close, 14).rsi()
    f["macd_hist"] = ta.trend.MACD(close).macd_diff()
    ema12 = ta.trend.EMAIndicator(close, 12).ema_indicator()
    ema26 = ta.trend.EMAIndicator(close, 26).ema_indicator()
    f["ema_cross"] = (ema12 - ema26) / ema26  # normalized

    # Mean reversion
    bb = ta.volatility.BollingerBands(close)
    bband_range = bb.bollinger_hband() - bb.bollinger_lband()
    f["boll_pct_b"] = (close - bb.bollinger_lband()) / bband_range.replace(0, np.nan)

    # Volatility / volume
    f["atr_pct"] = ta.volatility.AverageTrueRange(high, low, close).average_true_range() / close
    vol_mean = vol.rolling(50).mean()
    vol_std = vol.rolling(50).std().replace(0, np.nan)
    f["vol_norm"] = (vol - vol_mean) / vol_std

    f = f.replace([np.inf, -np.inf], np.nan).fillna(0)
    return f


class MLAgent:
    def __init__(self):
        self.lstm = None
        self.xgb = None
        self._trained_steps = 0
        self._online_buffer: list[np.ndarray] = []  # rolling feature buffer
        self._online_labels: list[float] = []
        self._load()

    def _load(self):
        """Load pre-trained models from disk if available."""
        try:
            import torch
            from models.lstm_price_model import LSTMPriceModel

            path = os.path.join(cfg.model_dir, "lstm.pt")
            if os.path.exists(path):
                self.lstm = LSTMPriceModel(input_size=N_FEATURES, hidden=64, layers=2)
                self.lstm.load_state_dict(
                    torch.load(path, map_location="cpu", weights_only=True)
                )
                self.lstm.eval()
                log.info("[ml] LSTM model loaded from disk")
        except Exception as e:
            log.warning(f"[ml] LSTM load failed (will use XGB only): {e}")

        try:
            import xgboost as xgb

            path = os.path.join(cfg.model_dir, "xgb.json")
            if os.path.exists(path):
                self.xgb = xgb.XGBClassifier()
                self.xgb.load_model(path)
                log.info("[ml] XGBoost model loaded from disk")
        except Exception as e:
            log.warning(f"[ml] XGB load failed (will use statistical baseline): {e}")

    def _xgb_predict(self, feats: pd.DataFrame) -> float:
        """Get XGBoost P(up) for the latest bar. Returns 0.5 if no model."""
        if self.xgb is None:
            return 0.5
        try:
            # Drop return_1 from features (it's target-correlated for next bar)
            cols = [c for c in feats.columns if c != "return_1"]
            last = feats[cols].iloc[[-1]].values
            prob = float(self.xgb.predict_proba(last)[0][1])
            return np.clip(prob, 0.02, 0.98)
        except Exception as e:
            log.debug(f"[ml] xgb predict error: {e}")
            return 0.5

    def _lstm_predict(self, feats: pd.DataFrame) -> float:
        """Get LSTM predicted next-bar return. Returns 0.0 if no model."""
        if self.lstm is None:
            return 0.0
        try:
            import torch

            seq = feats.values[-32:]
            if len(seq) < 32:
                return 0.0
            with torch.no_grad():
                out = self.lstm(torch.tensor(seq[None], dtype=torch.float32))
            return float(out.squeeze().item())
        except Exception as e:
            log.debug(f"[ml] lstm predict error: {e}")
            return 0.0

    def predict(self, df: pd.DataFrame) -> dict:
        """
        Predict next-bar direction from OHLCV DataFrame.

        Returns:
            probUp        — calibrated P(price goes up next bar) in [0, 1]
            expectedReturn— LSTM point estimate of next-bar return
            signal        — normalised score in [-1, 1]
            confidence    — |probUp - 0.5| * 2 (0 = no edge, 1 = max edge)
            trainedSteps  — number of predictions made (proxy for experience)
            rationale     — human-readable explanation
        """
        if len(df) < 30:
            return {
                "probUp": 0.5, "expectedReturn": 0.0, "signal": 0.0,
                "confidence": 0.0, "trainedSteps": self._trained_steps,
                "rationale": "Insufficient data (< 30 bars)",
            }

        feats = build_features(df)

        xgb_prob = self._xgb_predict(feats)      # P(up) in [0,1]
        lstm_ret  = self._lstm_predict(feats)     # raw return estimate

        # Convert LSTM return to probability using sigmoid-like mapping
        # lstm_ret typically in [-0.01, +0.01] for 1m bars → scale up
        lstm_prob = 0.5 + np.tanh(lstm_ret * 100) * 0.45  # maps ±0.01 → ±0.43

        # Ensemble: if both models loaded, weighted average; otherwise use available
        if self.xgb is not None and self.lstm is not None:
            prob_up = 0.55 * xgb_prob + 0.45 * lstm_prob  # XGB slightly higher weight
        elif self.xgb is not None:
            prob_up = xgb_prob
        elif self.lstm is not None:
            prob_up = lstm_prob
        else:
            # Pure statistical baseline: momentum from last 3 returns
            last_ret = feats["return_1"].iloc[-3:].mean()
            prob_up = 0.5 + np.tanh(last_ret * 50) * 0.3

        prob_up = float(np.clip(prob_up, 0.02, 0.98))
        signal  = float((prob_up - 0.5) * 2)          # [-1, 1]
        confidence = float(abs(prob_up - 0.5) * 2)    # [0, 1]

        self._trained_steps += 1

        rationale = (
            f"XGB P(up)={xgb_prob:.2f} | LSTM ret={lstm_ret:.5f} (→{lstm_prob:.2f}) | "
            f"ensemble={prob_up:.3f} | steps={self._trained_steps}"
        )
        log.debug(f"[ml] {rationale}")

        return {
            "probUp": prob_up,
            "expectedReturn": float(lstm_ret),
            "signal": signal,
            "confidence": confidence,
            "trainedSteps": self._trained_steps,
            "rationale": rationale,
        }
