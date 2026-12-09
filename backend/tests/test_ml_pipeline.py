"""End-to-end regression tests for the NeuroTrade ML pipeline.

Verifies every critical invariant:
  1. Feature engineering produces 9 finite, price-scale-invariant features in canonical order.
  2. make_sequences aligns window ending at bar t with target[t] (t -> t+1, no off-by-one).
  3. prepare_symbol_split drops warmup & final NaN bar and enforces a SEQ_LEN purge gap.
  4. XGBoost target has both classes (0 and 1), trains, saves, loads, and predicts with all 9 features.
  5. LSTM trains (including batch-size=1 edge case), saves checkpoint + scaler, loads with weights_only=True, and predicts.
  6. MLAgent ensemble loads both models and returns calibrated probUp, expectedReturn, signal, confidence, and features.
"""
from __future__ import annotations
import os as _os, sys as _sys
_BACKEND_ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND_ROOT not in _sys.path:
    _sys.path.insert(0, _BACKEND_ROOT)
import json
import os
import tempfile
import numpy as np
import pandas as pd

from services.ml.ml_agent import FEATURE_COLS, MLAgent, N_FEATURES, SEQ_LEN, WARMUP_BARS, build_features
from services.ml.lstm_price_model import make_sequences
from services.ml.train import evaluate_ensemble, prepare_symbol_split, train_lstm, train_xgb


def _make_synthetic_ohlcv(n: int = 600, base_price: float = 50_000.0, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    # Mild AR(1) momentum + noise so signal exists without degeneracy
    eps = rng.normal(0.0, 0.0015, size=n)
    rets = np.zeros(n)
    for i in range(1, n):
        rets[i] = 0.25 * rets[i - 1] + eps[i]
    close = base_price * np.exp(np.cumsum(rets))
    open_ = np.roll(close, 1)
    open_[0] = base_price
    spread = np.abs(rng.normal(0.0, 0.0008, size=n)) * close
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - spread
    volume = rng.lognormal(mean=4.0, sigma=0.6, size=n)
    ts = pd.date_range("2026-01-01", periods=n, freq="1min", tz="UTC")
    return pd.DataFrame(
        {"ts": ts, "open": open_, "high": high, "low": low, "close": close, "volume": volume}
    )


def test_features_scale_invariant():
    df_btc = _make_synthetic_ohlcv(200, base_price=70_000.0, seed=1)
    df_sol = df_btc.copy()
    scale = 150.0 / 70_000.0
    for col in ("open", "high", "low", "close"):
        df_sol[col] = df_btc[col] * scale

    f_btc = build_features(df_btc)
    f_sol = build_features(df_sol)

    assert list(f_btc.columns) == FEATURE_COLS
    assert f_btc.shape == (200, N_FEATURES)
    assert np.isfinite(f_btc.values).all()
    # Every single one of the 9 features must be invariant to price scaling!
    diff = np.max(np.abs(f_btc.iloc[WARMUP_BARS:].values - f_sol.iloc[WARMUP_BARS:].values))
    assert diff < 1e-6, f"Features not scale-invariant: max diff={diff}"
    print("[PASS] test_features_scale_invariant")


def test_make_sequences_alignment():
    # Feature value at index t equals t; target at index t equals t * 10
    feats = np.arange(50 * N_FEATURES, dtype=np.float32).reshape(50, N_FEATURES)
    targets = np.arange(50, dtype=np.float32) * 10.0
    X, y = make_sequences(feats, targets, seq_len=SEQ_LEN)

    assert len(X) == 50 - SEQ_LEN + 1
    assert X.shape == (19, SEQ_LEN, N_FEATURES)
    # Window 0 covers indices 0..31 -> target must be targets[31] (NOT targets[32]!)
    assert np.allclose(X[0, -1], feats[SEQ_LEN - 1])
    assert y[0] == targets[SEQ_LEN - 1]
    # Last window covers indices 18..49 -> target must be targets[49]
    assert np.allclose(X[-1, -1], feats[49])
    assert y[-1] == targets[49]
    print("[PASS] test_make_sequences_alignment")


def test_split_and_end_to_end_train_predict():
    df_btc = _make_synthetic_ohlcv(500, base_price=68_000.0, seed=42)
    df_eth = _make_synthetic_ohlcv(500, base_price=2_500.0, seed=99)

    splits = [prepare_symbol_split(df_btc), prepare_symbol_split(df_eth)]

    # Verify purge gap & non-degenerate binary targets
    for s in splits:
        assert set(np.unique(s["y_cls_tr"])) == {0, 1}, "Training labels must contain both 0 and 1!"
        assert set(np.unique(s["y_cls_va"])) == {0, 1}, "Validation labels must contain both 0 and 1!"
        # total valid rows = 500 - 50 (warmup) - 1 (last NaN) = 449
        # train + purge(SEQ_LEN) + val == 449
        assert len(s["X_tr"]) + SEQ_LEN + len(s["X_va"]) == 500 - WARMUP_BARS - 1

    X_tr = np.concatenate([s["X_tr"] for s in splits], axis=0)
    y_cls_tr = np.concatenate([s["y_cls_tr"] for s in splits], axis=0)
    X_va = np.concatenate([s["X_va"] for s in splits], axis=0)
    y_cls_va = np.concatenate([s["y_cls_va"] for s in splits], axis=0)

    with tempfile.TemporaryDirectory() as tmpdir:
        xgb_model, xgb_m = train_xgb(X_tr, y_cls_tr, X_va, y_cls_va, tmpdir)
        # Use batch_size that produces a size-1 remainder batch to verify squeeze(-1) safety
        _, lstm_m, lstm_eval = train_lstm(splits, tmpdir, epochs=6, batch_size=64, patience=5)
        ens_m = evaluate_ensemble(xgb_model, splits, lstm_eval)

        meta = {
            "train_bars": int(len(X_tr)),
            "val_bars": int(len(X_va)),
            "xgb": xgb_m,
            "lstm": lstm_m,
            "ensemble": ens_m,
        }
        with open(os.path.join(tmpdir, "metadata.json"), "w", encoding="utf-8") as fh:
            json.dump(meta, fh)

        # Load via MLAgent and run inference on fresh OHLCV
        agent = MLAgent(model_dir=tmpdir)
        assert agent.xgb is not None, "XGBoost failed to load!"
        assert agent.lstm is not None, "LSTM failed to load!"
        assert agent.scaler_mean is not None and len(agent.scaler_mean) == N_FEATURES

        out = agent.predict(df_btc.tail(120).reset_index(drop=True))
        assert out["mode"] == "ensemble", f"Expected ensemble mode, got {out['mode']}"
        assert out["modelsLoaded"] == {"xgb": True, "lstm": True}
        assert 0.02 <= out["probUp"] <= 0.98
        assert -1.0 <= out["signal"] <= 1.0
        assert 0.0 <= out["confidence"] <= 1.0
        assert out["trainedSteps"] == len(X_tr)
        assert out["features"] is not None and list(out["features"].keys()) == FEATURE_COLS
        assert out["xgbProbUp"] is not None and out["lstmProbUp"] is not None
        print(f"[PASS] test_split_and_end_to_end_train_predict | out={out['rationale']}")


if __name__ == "__main__":
    test_features_scale_invariant()
    test_make_sequences_alignment()
    test_split_and_end_to_end_train_predict()
    print("ALL ML PIPELINE TESTS PASSED!")
