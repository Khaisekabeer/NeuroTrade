"""ML Agent — Multi-Timeframe Explainable LSTM + XGBoost Ensemble.

Features:
  - Per-timeframe model registry: backend/models/saved/{1m,5m,15m,1h,4h,1d}/
    Switching timeframe automatically loads the exact model trained for that horizon.
  - Exact per-prediction XGBoost TreeSHAP contributions (pred_contribs=True).
  - Exact per-prediction PyTorch LSTM layer & temporal saliency attribution
    (input × gradient across recent 4 bars / mid 12 bars / early 16 bars + per-feature weights).
  - Transparent timeframeMatched indicator when a requested timeframe is not yet trained.
"""
from __future__ import annotations
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd
import ta

from shared.config import SUPPORTED_TIMEFRAMES, cfg

log = logging.getLogger("ml_agent")

# Canonical feature contract — shared by train.py, ml_agent.py, and backtest.py
FEATURE_COLS: list[str] = [
    "return_1",
    "return_3",
    "return_6",
    "rsi",
    "macd_hist",
    "ema_cross",
    "boll_pct_b",
    "atr_pct",
    "vol_norm",
]
N_FEATURES = len(FEATURE_COLS)
SEQ_LEN = 32
WARMUP_BARS = 50


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Build a price-scale-invariant 9-feature matrix from OHLCV data."""
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    vol = df["volume"].astype(float)
    safe_close = close.replace(0, np.nan)

    f = pd.DataFrame(index=df.index)

    # 1-3. Multi-horizon momentum
    f["return_1"] = close.pct_change(1)
    f["return_3"] = close.pct_change(3)
    f["return_6"] = close.pct_change(6)

    # 4-6. Trend indicators (price-normalized)
    f["rsi"] = ta.momentum.RSIIndicator(close, window=14).rsi()
    f["macd_hist"] = ta.trend.MACD(close).macd_diff() / safe_close
    ema12 = ta.trend.EMAIndicator(close, window=12).ema_indicator()
    ema26 = ta.trend.EMAIndicator(close, window=26).ema_indicator()
    f["ema_cross"] = (ema12 - ema26) / ema26.replace(0, np.nan)

    # 7. Mean reversion
    bb = ta.volatility.BollingerBands(close, window=20)
    bband_range = (bb.bollinger_hband() - bb.bollinger_lband()).replace(0, np.nan)
    f["boll_pct_b"] = (close - bb.bollinger_lband()) / bband_range

    # 8. Relative volatility
    f["atr_pct"] = ta.volatility.AverageTrueRange(high, low, close, window=14).average_true_range() / safe_close

    # 9. Volume anomaly (z-score over rolling 50 bars, clipped to prevent spike blowups)
    vol_mean = vol.rolling(50, min_periods=10).mean()
    vol_std = vol.rolling(50, min_periods=10).std().replace(0, np.nan)
    f["vol_norm"] = ((vol - vol_mean) / vol_std).clip(-5.0, 5.0)

    f = f[FEATURE_COLS].replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return f


@dataclass
class _ModelBundle:
    directory: str
    trained_tf: Optional[str] = None
    xgb: object = None
    lstm: object = None
    seq_len: int = SEQ_LEN
    feature_cols: list[str] = field(default_factory=lambda: list(FEATURE_COLS))
    scaler_mean: Optional[np.ndarray] = None
    scaler_std: Optional[np.ndarray] = None
    target_mean: float = 0.0
    target_std: float = 0.002
    metadata: dict = field(default_factory=dict)


def _load_bundle_from_dir(directory: str) -> Optional[_ModelBundle]:
    if not os.path.isdir(directory):
        return None
    xgb_path = os.path.join(directory, "xgb.json")
    lstm_path = os.path.join(directory, "lstm.pt")
    meta_path = os.path.join(directory, "metadata.json")
    if not os.path.exists(xgb_path) and not os.path.exists(lstm_path):
        return None

    b = _ModelBundle(directory=directory)

    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                b.metadata = json.load(fh)
            b.trained_tf = b.metadata.get("timeframe")
        except Exception as e:
            log.warning(f"[ml] metadata load failed ({meta_path}): {e}")

    if os.path.exists(lstm_path):
        try:
            import torch
            from services.ml.lstm_price_model import LSTMPriceModel

            ckpt = torch.load(lstm_path, map_location="cpu", weights_only=True)
            if isinstance(ckpt, dict) and "state_dict" in ckpt:
                mcfg = ckpt.get("config", {})
                b.seq_len = int(mcfg.get("seq_len", SEQ_LEN))
                b.feature_cols = list(ckpt.get("feature_cols", FEATURE_COLS))
                model = LSTMPriceModel(
                    input_size=int(mcfg.get("input_size", len(b.feature_cols))),
                    hidden=int(mcfg.get("hidden", 64)),
                    layers=int(mcfg.get("layers", 2)),
                    dropout=float(mcfg.get("dropout", 0.1)),
                )
                model.load_state_dict(ckpt["state_dict"])
                if "scaler_mean" in ckpt and "scaler_std" in ckpt:
                    b.scaler_mean = np.asarray(ckpt["scaler_mean"], dtype=np.float32)
                    std = np.asarray(ckpt["scaler_std"], dtype=np.float32)
                    b.scaler_std = np.where(std < 1e-8, 1.0, std)
                b.target_mean = float(ckpt.get("target_mean", 0.0))
                b.target_std = max(float(ckpt.get("target_std", 0.002)), 1e-6)
            else:
                model = LSTMPriceModel(input_size=N_FEATURES, hidden=64, layers=2)
                model.load_state_dict(ckpt)
            model.eval()
            b.lstm = model
            log.info(f"[ml] LSTM model loaded from {lstm_path}")
        except Exception as e:
            log.warning(f"[ml] LSTM load failed ({lstm_path}): {e}")

    if os.path.exists(xgb_path):
        try:
            import xgboost as xgb

            clf = xgb.XGBClassifier()
            clf.load_model(xgb_path)
            b.xgb = clf
            log.info(f"[ml] XGBoost model loaded from {xgb_path}")
        except Exception as e:
            log.warning(f"[ml] XGB load failed ({xgb_path}): {e}")

    return b


class MLAgent:
    def __init__(self, model_dir: Optional[str] = None):
        self.model_dir = model_dir or cfg.model_dir
        self._bundles: dict[str, _ModelBundle] = {}
        self._root_bundle: Optional[_ModelBundle] = None
        self._pred_count: int = 0
        self._load()

    def reload(self):
        """Reload all per-timeframe models from disk (e.g. after retraining)."""
        self._bundles.clear()
        self._root_bundle = None
        self._load()

    def _load(self):
        """Load per-timeframe models from models/saved/{tf}/ plus legacy root fallback."""
        self._root_bundle = _load_bundle_from_dir(self.model_dir)
        for tf in SUPPORTED_TIMEFRAMES:
            tf_dir = os.path.join(self.model_dir, tf)
            b = _load_bundle_from_dir(tf_dir)
            if b is not None:
                b.trained_tf = b.trained_tf or tf
                self._bundles[tf] = b
        # Register root bundle under its recorded timeframe if that subfolder isn't present
        if self._root_bundle and self._root_bundle.trained_tf:
            rtf = self._root_bundle.trained_tf
            if rtf not in self._bundles:
                self._bundles[rtf] = self._root_bundle

    def _resolve_bundle(self, timeframe: Optional[str] = None) -> tuple[Optional[_ModelBundle], bool]:
        """Resolve best model bundle for `timeframe` and whether it is an exact match."""
        tf = timeframe or cfg.timeframe
        if tf in self._bundles:
            return self._bundles[tf], True
        if self._root_bundle is not None:
            matched = self._root_bundle.trained_tf == tf
            return self._root_bundle, matched
        if self._bundles:
            # Fallback to closest available trained timeframe (prefer 5m/15m/1h)
            for pref in ("5m", "15m", "1h", "1m", "4h", "1d"):
                if pref in self._bundles:
                    return self._bundles[pref], False
            any_b = next(iter(self._bundles.values()))
            return any_b, False
        return None, False

    # Backward-compatible property accessors for active timeframe
    @property
    def _active(self) -> Optional[_ModelBundle]:
        b, _ = self._resolve_bundle(cfg.timeframe)
        return b

    @property
    def xgb(self):
        b = self._active
        return b.xgb if b else None

    @property
    def lstm(self):
        b = self._active
        return b.lstm if b else None

    @property
    def metadata(self) -> dict:
        b = self._active
        return b.metadata if b else {}

    @property
    def feature_cols(self) -> list[str]:
        b = self._active
        return b.feature_cols if b else list(FEATURE_COLS)

    @property
    def seq_len(self) -> int:
        b = self._active
        return b.seq_len if b else SEQ_LEN

    @property
    def scaler_mean(self) -> Optional[np.ndarray]:
        b = self._active
        return b.scaler_mean if b else None

    @property
    def scaler_std(self) -> Optional[np.ndarray]:
        b = self._active
        return b.scaler_std if b else None

    @property
    def target_mean(self) -> float:
        b = self._active
        return b.target_mean if b else 0.0

    @property
    def target_std(self) -> float:
        b = self._active
        return b.target_std if b else 0.002

    def timeframe_matrix(self) -> list[dict]:
        """Return training & evaluation status across every supported trading timeframe."""
        out = []
        for tf in SUPPORTED_TIMEFRAMES:
            b = self._bundles.get(tf)
            meta = b.metadata if b else {}
            out.append(
                {
                    "timeframe": tf,
                    "trained": b is not None and (b.xgb is not None or b.lstm is not None),
                    "active": tf == cfg.timeframe,
                    "modelsLoaded": {
                        "xgb": bool(b and b.xgb is not None),
                        "lstm": bool(b and b.lstm is not None),
                    },
                    "trainedAt": meta.get("trained_at"),
                    "trainBars": meta.get("train_bars", 0),
                    "valBars": meta.get("val_bars", 0),
                    "xgbValAcc": meta.get("xgb", {}).get("val_accuracy"),
                    "xgbValAuc": meta.get("xgb", {}).get("val_auc"),
                    "lstmMaeBps": meta.get("lstm", {}).get("val_mae_bps"),
                    "ensembleValAcc": meta.get("ensemble", {}).get("val_accuracy"),
                    "highConfAcc": meta.get("ensemble", {}).get("high_conf_accuracy"),
                }
            )
        return out

    def _xgb_predict_and_explain(
        self, bundle: _ModelBundle, feats: pd.DataFrame
    ) -> tuple[Optional[float], dict[str, float], float]:
        """Run XGBoost inference + exact native TreeSHAP contributions (in log-odds)."""
        if bundle.xgb is None:
            return None, {}, 0.0
        try:
            import xgboost as xgb

            cols = bundle.feature_cols
            last = feats[cols].iloc[[-1]].values.astype(np.float32)
            probs = bundle.xgb.predict_proba(last)[0]
            prob = float(probs[1]) if len(probs) > 1 else float(probs[0])
            prob = float(np.clip(prob, 0.02, 0.98))

            shap_map: dict[str, float] = {}
            base_val = 0.0
            try:
                dmat = xgb.DMatrix(last, feature_names=cols)
                contribs = bundle.xgb.get_booster().predict(dmat, pred_contribs=True)[0]
                for idx, col in enumerate(cols):
                    shap_map[col] = round(float(contribs[idx]), 4)
                base_val = round(float(contribs[-1]), 4)
            except Exception as se:
                log.debug(f"[ml] TreeSHAP skipped: {se}")

            return prob, shap_map, base_val
        except Exception as e:
            log.warning(f"[ml] xgb predict error: {e}")
            return None, {}, 0.0

    def _lstm_predict_and_explain(
        self, bundle: _ModelBundle, feats: pd.DataFrame
    ) -> tuple[Optional[float], dict]:
        """Run PyTorch LSTM inference + input×gradient layer & temporal window attribution."""
        if bundle.lstm is None or len(feats) < bundle.seq_len:
            return None, {}
        try:
            import torch

            seq_np = feats[bundle.feature_cols].values[-bundle.seq_len :].astype(np.float32)
            if bundle.scaler_mean is not None and bundle.scaler_std is not None:
                seq_np = (seq_np - bundle.scaler_mean) / bundle.scaler_std
                seq_np = np.clip(seq_np, -10.0, 10.0)

            x = torch.tensor(seq_np[None], dtype=torch.float32, requires_grad=True)
            bundle.lstm.zero_grad(set_to_none=True)

            # Inspect LSTM hidden states + output head
            lstm_out, _ = bundle.lstm.lstm(x)
            last_hidden = lstm_out[:, -1, :]
            pred_t = bundle.lstm.head(last_hidden).squeeze()
            pred_t.backward()

            pred_scaled = float(pred_t.detach().item())
            pred_raw = float(pred_scaled * bundle.target_std + bundle.target_mean)
            hidden_norm = float(torch.linalg.vector_norm(last_hidden.detach()).item())

            # Input x Gradient saliency attribution over (seq_len, n_features)
            attr = (x.grad.detach() * x.detach()).abs().squeeze(0).numpy()  # (32, 9)
            total_attr = float(attr.sum()) + 1e-12

            # Temporal bucket focus
            rec_4 = float(attr[-4:].sum() / total_attr)
            mid_12 = float(attr[-16:-4].sum() / total_attr) if bundle.seq_len >= 16 else 0.0
            early_16 = float(attr[:-16].sum() / total_attr) if bundle.seq_len > 16 else 0.0

            # Per-feature LSTM attribution share (sums to 1.0)
            feat_shares = attr.sum(axis=0) / total_attr
            feat_attr = {
                col: round(float(feat_shares[i]), 4)
                for i, col in enumerate(bundle.feature_cols)
            }

            info = {
                "predZScore": round(pred_scaled, 3),
                "hiddenNorm": round(hidden_norm, 3),
                "temporalFocus": {
                    "recent4Bars": round(rec_4, 3),
                    "mid12Bars": round(mid_12, 3),
                    "early16Bars": round(early_16, 3),
                },
                "featureAttribution": feat_attr,
            }
            return pred_raw, info
        except Exception as e:
            log.warning(f"[ml] lstm predict error: {e}")
            return None, {}

    def _return_to_prob(self, bundle: Optional[_ModelBundle], ret: float) -> float:
        t_std = bundle.target_std if bundle else 0.002
        scale = max(t_std * 2.0, 1e-4)
        return float(0.5 + np.tanh(ret / scale) * 0.45)

    def predict(self, df: pd.DataFrame, timeframe: Optional[str] = None) -> dict:
        """Predict next-bar direction + return with full SHAP & LSTM layer explainability."""
        req_tf = timeframe or cfg.timeframe
        bundle, tf_matched = self._resolve_bundle(req_tf)
        model_tf = bundle.trained_tf if bundle else None
        trained_steps = int(bundle.metadata.get("train_bars", 0)) if bundle else 0

        if len(df) < 30:
            return {
                "probUp": 0.5,
                "expectedReturn": 0.0,
                "signal": 0.0,
                "confidence": 0.0,
                "trainedSteps": trained_steps,
                "mode": "insufficient_data",
                "timeframe": req_tf,
                "modelTimeframe": model_tf,
                "timeframeMatched": tf_matched,
                "modelsLoaded": {"xgb": bool(bundle and bundle.xgb), "lstm": bool(bundle and bundle.lstm)},
                "features": None,
                "explain": None,
                "rationale": f"Insufficient data ({len(df)} < 30 bars)",
            }

        feats = build_features(df)
        cols = bundle.feature_cols if bundle else list(FEATURE_COLS)
        latest_features = {col: float(feats[col].iloc[-1]) for col in cols}

        xgb_prob, xgb_shap, xgb_base = (
            self._xgb_predict_and_explain(bundle, feats) if bundle else (None, {}, 0.0)
        )
        lstm_ret, lstm_info = (
            self._lstm_predict_and_explain(bundle, feats) if bundle else (None, {})
        )
        lstm_prob = self._return_to_prob(bundle, lstm_ret) if lstm_ret is not None else None

        if xgb_prob is not None and lstm_prob is not None and lstm_ret is not None:
            mode = "ensemble"
            prob_up = 0.55 * xgb_prob + 0.45 * lstm_prob
            expected_return = lstm_ret
        elif xgb_prob is not None:
            mode = "xgb_only"
            prob_up = xgb_prob
            atr_pct = max(latest_features.get("atr_pct", 0.002), 1e-4)
            expected_return = (prob_up - 0.5) * 2.0 * atr_pct * 0.5
        elif lstm_prob is not None and lstm_ret is not None:
            mode = "lstm_only"
            prob_up = lstm_prob
            expected_return = lstm_ret
        else:
            mode = "baseline"
            last_ret = float(feats["return_1"].iloc[-3:].mean())
            prob_up = float(0.5 + np.tanh(last_ret * 50.0) * 0.3)
            expected_return = last_ret

        prob_up = float(np.clip(prob_up, 0.02, 0.98))
        signal = float((prob_up - 0.5) * 2.0)
        confidence = float(abs(prob_up - 0.5) * 2.0)
        self._pred_count += 1

        # Build structured human-readable explainability drivers
        top_drivers = sorted(xgb_shap.items(), key=lambda kv: -abs(kv[1]))[:3]
        drivers_str = ", ".join(f"{k}({v:+.3f})" for k, v in top_drivers) if top_drivers else ""
        tf_note = "" if tf_matched or not model_tf else f" [fallback {model_tf} model on {req_tf}]"

        if mode == "ensemble":
            rationale = (
                f"{req_tf} Ensemble [XGB={xgb_prob:.2f}, LSTM={lstm_prob:.2f} (ret={lstm_ret*100:+.3f}%)] "
                f"→ P(up)={prob_up:.3f}"
                + (f" | Top SHAP: {drivers_str}" if drivers_str else "")
                + tf_note
            )
        elif mode == "xgb_only":
            rationale = f"{req_tf} XGB-only P(up)={prob_up:.3f}" + (f" | SHAP: {drivers_str}" if drivers_str else "") + tf_note
        elif mode == "lstm_only":
            rationale = f"{req_tf} LSTM-only ret={lstm_ret*100:+.3f}% → P(up)={prob_up:.3f}" + tf_note
        else:
            rationale = f"Untrained baseline ({req_tf}) P(up)={prob_up:.3f} — train in ML Lab"

        return {
            "probUp": prob_up,
            "expectedReturn": float(expected_return),
            "signal": signal,
            "confidence": confidence,
            "trainedSteps": trained_steps,
            "predictionsCount": self._pred_count,
            "mode": mode,
            "timeframe": req_tf,
            "modelTimeframe": model_tf,
            "timeframeMatched": tf_matched,
            "modelsLoaded": {"xgb": bool(bundle and bundle.xgb), "lstm": bool(bundle and bundle.lstm)},
            "xgbProbUp": xgb_prob,
            "lstmProbUp": lstm_prob,
            "features": latest_features,
            "explain": {
                "xgbShap": xgb_shap,
                "xgbBaseLogOdds": xgb_base,
                "lstmLayers": lstm_info,
                "topDrivers": [{"feature": k, "shap": v, "value": latest_features.get(k, 0.0)} for k, v in top_drivers],
            },
            "rationale": rationale,
        }
