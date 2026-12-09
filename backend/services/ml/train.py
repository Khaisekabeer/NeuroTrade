"""Train the LSTM + XGBoost models on historical crypto OHLCV klines.

Usage:
  python train.py --symbols BTC/USDT,ETH/USDT,SOL/USDT --timeframe 1m --bars 5000 --epochs 80
  python train.py --symbol BTC/USDT --epochs 80
"""
from __future__ import annotations
import os as _os, sys as _sys
_BACKEND_ROOT = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
if _BACKEND_ROOT not in _sys.path:
    _sys.path.insert(0, _BACKEND_ROOT)
import argparse
import asyncio
import copy
import json
import os
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.metrics import log_loss, roc_auc_score

from shared.config import SUPPORTED_TIMEFRAMES, cfg
from services.trade.exchange.bitget_client import BitgetClient
from services.ml.ml_agent import FEATURE_COLS, N_FEATURES, SEQ_LEN, WARMUP_BARS, build_features
from services.ml.lstm_price_model import LSTMPriceModel, make_sequences
from shared.timeseries_store import ts_store

_TF_MS = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


def _timeframe_to_ms(tf: str) -> int:
    return _TF_MS.get(tf, 60_000)


async def fetch_long_history(
    symbol: str,
    bars: int = 5000,
    timeframe: str | None = None,
    source: str = "auto",
) -> pd.DataFrame:
    """Fetch up to `bars` historical OHLCV candles from Bitget (with yfinance fallback)."""
    tf = timeframe or cfg.timeframe
    tf_ms = _timeframe_to_ms(tf)
    min_needed = WARMUP_BARS + SEQ_LEN + 50
    client = BitgetClient(paper=True)

    try:
        # 1) Try Bitget public REST pagination unless yfinance explicitly requested
        if source in ("auto", "bitget"):
            try:
                all_chunks: list[pd.DataFrame] = []
                total_unique = 0
                seen_ts: set[int] = set()

                # Initial latest batch
                raw = await client.ex.fetch_ohlcv(symbol, timeframe=tf, limit=1000)
                if raw:
                    df0 = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
                    all_chunks.append(df0)
                    seen_ts.update(int(x) for x in df0["ts"].values)
                    total_unique = len(seen_ts)
                    oldest_ts = int(df0["ts"].iloc[0])
                    chunk_size = max(len(df0), 100)

                    # Walk backwards in time using unified CCXT `since`
                    max_pages = max(10, (bars // chunk_size) + 5)
                    for _ in range(max_pages):
                        if total_unique >= bars:
                            break
                        since_ms = oldest_ts - chunk_size * tf_ms
                        raw_prev = await client.ex.fetch_ohlcv(
                            symbol, timeframe=tf, since=since_ms, limit=chunk_size
                        )
                        if not raw_prev:
                            break
                        dfp = pd.DataFrame(raw_prev, columns=["ts", "open", "high", "low", "close", "volume"])
                        new_oldest = int(dfp["ts"].iloc[0])
                        if new_oldest >= oldest_ts:
                            # Exchange stopped returning older bars — avoid infinite loop
                            break
                        all_chunks.append(dfp)
                        seen_ts.update(int(x) for x in dfp["ts"].values)
                        total_unique = len(seen_ts)
                        oldest_ts = new_oldest

                if all_chunks:
                    full = (
                        pd.concat(all_chunks, ignore_index=True)
                        .drop_duplicates("ts")
                        .sort_values("ts")
                        .reset_index(drop=True)
                    )
                    full["ts"] = pd.to_datetime(full["ts"], unit="ms", utc=True)
                    full = full.dropna(subset=["open", "high", "low", "close", "volume"]).tail(bars).reset_index(drop=True)
                    if len(full) >= min_needed or source == "bitget":
                        print(f"[train] {symbol}: fetched {len(full)} bars ({tf}) from Bitget")
                        return full
                    print(
                        f"[train] {symbol}: Bitget returned only {len(full)} bars (< {min_needed}), "
                        "trying yfinance fallback..."
                    )
            except Exception as e:
                if source == "bitget":
                    raise
                print(f"[train] {symbol}: Bitget fetch failed ({e}), falling back to yfinance...")

        # 2) Yahoo Finance fallback (free, no keys needed)
        df_yf = await client._fetch_ohlcv_yfinance(symbol, tf, limit=bars)
        if not df_yf.empty:
            df_yf = (
                df_yf.drop_duplicates("ts")
                .sort_values("ts")
                .dropna(subset=["open", "high", "low", "close", "volume"])
                .tail(bars)
                .reset_index(drop=True)
            )
            print(f"[train] {symbol}: fetched {len(df_yf)} bars ({tf}) from yfinance")
            return df_yf

        raise RuntimeError(f"No historical OHLCV data fetched for {symbol} ({tf})")
    finally:
        await client.close()


def prepare_symbol_split(
    df: pd.DataFrame,
    val_ratio: float = 0.2,
) -> dict[str, np.ndarray]:
    """Build features + aligned forward next-bar targets and perform a leak-free chronological split.

    - Drops the first WARMUP_BARS (50) rows so rolling indicators have no zero-fill artifacts.
    - Drops the final row because its next-bar return is unknown (NaN).
    - Leaves a purge gap of SEQ_LEN bars between train and validation so no LSTM
      validation window overlaps any training bar.
    """
    feats_df = build_features(df)
    next_ret = df["close"].astype(float).pct_change(1).shift(-1)

    # Keep only bars after indicator warmup and before the final unlabelled bar
    valid_mask = next_ret.notna() & np.isfinite(next_ret)
    valid_mask.iloc[:WARMUP_BARS] = False

    X_all = feats_df.loc[valid_mask, FEATURE_COLS].values.astype(np.float32)
    y_reg_all = next_ret.loc[valid_mask].values.astype(np.float32)
    y_cls_all = (y_reg_all > 0.0).astype(np.int64)

    n = len(X_all)
    if n < SEQ_LEN * 3 + 20:
        raise ValueError(f"Not enough valid bars after warmup: got {n}, need >= {SEQ_LEN * 3 + 20}")

    val_size = max(int(n * val_ratio), SEQ_LEN + 10)
    train_end = n - val_size - SEQ_LEN  # purge gap of SEQ_LEN bars
    val_start = n - val_size

    if train_end < SEQ_LEN + 10:
        raise ValueError(f"Training split too small ({train_end} bars) for seq_len={SEQ_LEN}")

    return {
        "X_tr": X_all[:train_end],
        "y_reg_tr": y_reg_all[:train_end],
        "y_cls_tr": y_cls_all[:train_end],
        "X_va": X_all[val_start:],
        "y_reg_va": y_reg_all[val_start:],
        "y_cls_va": y_cls_all[val_start:],
    }


def train_xgb(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_va: np.ndarray,
    y_va: np.ndarray,
    model_dir: str,
) -> tuple[object, dict]:
    """Train XGBoost binary classifier on next-bar direction (up=1, down/flat=0)."""
    import xgboost as xgb

    unique_tr = np.unique(y_tr)
    if len(unique_tr) < 2:
        raise ValueError(f"XGBoost target has only one class in training set: {unique_tr}")

    pos_count = int(np.sum(y_tr == 1))
    neg_count = int(np.sum(y_tr == 0))
    scale_pos_weight = float(neg_count / max(pos_count, 1))

    model = xgb.XGBClassifier(
        n_estimators=400,
        max_depth=4,
        learning_rate=0.03,
        subsample=0.8,
        colsample_bytree=0.8,
        min_child_weight=5,
        reg_alpha=0.1,
        reg_lambda=1.0,
        scale_pos_weight=scale_pos_weight,
        eval_metric="logloss",
        early_stopping_rounds=30,
        random_state=42,
        n_jobs=-1,
    )
    model.fit(X_tr, y_tr, eval_set=[(X_va, y_va)], verbose=False)

    probs = np.clip(model.predict_proba(X_va)[:, 1], 1e-6, 1.0 - 1e-6)
    preds = (probs >= 0.5).astype(int)
    val_acc = float(np.mean(preds == y_va))
    val_ll = float(log_loss(y_va, probs, labels=[0, 1]))
    val_auc = float(roc_auc_score(y_va, probs)) if len(np.unique(y_va)) > 1 else 0.5

    importances = {
        col: round(float(imp), 4)
        for col, imp in zip(FEATURE_COLS, model.feature_importances_)
    }
    best_iter = int(getattr(model, "best_iteration", model.n_estimators))

    os.makedirs(model_dir, exist_ok=True)
    out_path = os.path.join(model_dir, "xgb.json")
    model.save_model(out_path)

    metrics = {
        "val_accuracy": round(val_acc, 4),
        "val_logloss": round(val_ll, 4),
        "val_auc": round(val_auc, 4),
        "train_pos_rate": round(float(pos_count / len(y_tr)), 4),
        "val_pos_rate": round(float(np.mean(y_va)), 4),
        "best_iteration": best_iter,
        "feature_importance": importances,
    }
    print(
        f"[train] XGBoost saved → {out_path} | "
        f"val_acc={val_acc:.3f} val_auc={val_auc:.3f} val_logloss={val_ll:.4f} (best_iter={best_iter})"
    )
    return model, metrics


def train_lstm(
    splits: list[dict[str, np.ndarray]],
    model_dir: str,
    epochs: int = 80,
    batch_size: int = 64,
    patience: int = 15,
) -> tuple[LSTMPriceModel, dict, dict]:
    """Train 2-layer PyTorch LSTM on standardized 32-bar feature windows."""
    torch.manual_seed(42)
    np.random.seed(42)

    # Fit feature & target scalers STRICTLY on training data (zero validation leakage)
    X_tr_concat = np.concatenate([s["X_tr"] for s in splits], axis=0)
    y_tr_concat = np.concatenate([s["y_reg_tr"] for s in splits], axis=0)

    scaler_mean = X_tr_concat.mean(axis=0).astype(np.float32)
    scaler_std = X_tr_concat.std(axis=0).astype(np.float32)
    scaler_std = np.where(scaler_std < 1e-8, 1.0, scaler_std)

    target_mean = float(y_tr_concat.mean())
    target_std = float(max(y_tr_concat.std(), 1e-6))

    # Build sliding 32-bar sequences PER SYMBOL so no window crosses symbol boundaries
    Xtr_list, ytr_list = [], []
    Xva_list, yva_list, yva_raw_list = [], [], []
    for s in splits:
        x_tr_norm = np.clip((s["X_tr"] - scaler_mean) / scaler_std, -10.0, 10.0)
        x_va_norm = np.clip((s["X_va"] - scaler_mean) / scaler_std, -10.0, 10.0)
        y_tr_norm = (s["y_reg_tr"] - target_mean) / target_std
        y_va_norm = (s["y_reg_va"] - target_mean) / target_std

        x_seq_tr, y_seq_tr = make_sequences(x_tr_norm, y_tr_norm, seq_len=SEQ_LEN)
        x_seq_va, y_seq_va = make_sequences(x_va_norm, y_va_norm, seq_len=SEQ_LEN)
        _, y_seq_va_raw = make_sequences(x_va_norm, s["y_reg_va"], seq_len=SEQ_LEN)

        if len(x_seq_tr) > 0:
            Xtr_list.append(x_seq_tr)
            ytr_list.append(y_seq_tr)
        if len(x_seq_va) > 0:
            Xva_list.append(x_seq_va)
            yva_list.append(y_seq_va)
            yva_raw_list.append(y_seq_va_raw)

    Xtr = torch.tensor(np.concatenate(Xtr_list, axis=0), dtype=torch.float32)
    ytr = torch.tensor(np.concatenate(ytr_list, axis=0), dtype=torch.float32)
    Xva = torch.tensor(np.concatenate(Xva_list, axis=0), dtype=torch.float32)
    yva = torch.tensor(np.concatenate(yva_list, axis=0), dtype=torch.float32)
    yva_raw = np.concatenate(yva_raw_list, axis=0)

    model = LSTMPriceModel(input_size=N_FEATURES, hidden=64, layers=2, dropout=0.1)
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, mode="min", factor=0.5, patience=5)
    loss_fn = nn.SmoothL1Loss(beta=1.0)

    best_val_loss = float("inf")
    best_epoch = 0
    best_state = copy.deepcopy(model.state_dict())
    no_improve = 0

    for ep in range(1, epochs + 1):
        model.train()
        idx = np.random.permutation(len(Xtr))
        train_loss_sum = 0.0
        n_batches = 0
        for i in range(0, len(idx), batch_size):
            b = idx[i : i + batch_size]
            opt.zero_grad()
            out = model(Xtr[b]).squeeze(-1)
            loss = loss_fn(out, ytr[b])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
            opt.step()
            train_loss_sum += float(loss.item())
            n_batches += 1

        train_loss = train_loss_sum / max(n_batches, 1)

        model.eval()
        with torch.no_grad():
            val_out = model(Xva).squeeze(-1)
            val_loss = float(loss_fn(val_out, yva).item())

        scheduler.step(val_loss)

        if val_loss < best_val_loss - 1e-6:
            best_val_loss = val_loss
            best_epoch = ep
            best_state = copy.deepcopy(model.state_dict())
            no_improve = 0
        else:
            no_improve += 1

        if ep == 1 or ep % 10 == 0 or no_improve == patience:
            print(
                f"[train] LSTM epoch {ep:3d}/{epochs} | "
                f"train_loss={train_loss:.5f} val_loss={val_loss:.5f} (best={best_val_loss:.5f}@{best_epoch})"
            )

        if no_improve >= patience:
            print(f"[train] LSTM early stopping at epoch {ep} (no improvement for {patience} epochs)")
            break

    model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        val_pred_scaled = model(Xva).squeeze(-1).numpy()
    val_pred_raw = val_pred_scaled * target_std + target_mean

    val_dir_acc = float(np.mean((val_pred_raw > 0.0) == (yva_raw > 0.0)))
    val_mae = float(np.mean(np.abs(val_pred_raw - yva_raw)))

    checkpoint = {
        "state_dict": best_state,
        "config": {
            "input_size": N_FEATURES,
            "hidden": 64,
            "layers": 2,
            "dropout": 0.1,
            "seq_len": SEQ_LEN,
        },
        "feature_cols": list(FEATURE_COLS),
        "scaler_mean": [float(v) for v in scaler_mean],
        "scaler_std": [float(v) for v in scaler_std],
        "target_mean": target_mean,
        "target_std": target_std,
    }

    os.makedirs(model_dir, exist_ok=True)
    out_path = os.path.join(model_dir, "lstm.pt")
    torch.save(checkpoint, out_path)

    metrics = {
        "best_epoch": best_epoch,
        "best_val_loss": round(best_val_loss, 5),
        "val_dir_accuracy": round(val_dir_acc, 4),
        "val_mae": round(val_mae, 6),
        "val_mae_bps": round(val_mae * 10_000, 2),
        "target_mean": round(target_mean, 7),
        "target_std": round(target_std, 6),
        "train_sequences": int(len(Xtr)),
        "val_sequences": int(len(Xva)),
    }
    print(
        f"[train] LSTM saved → {out_path} | "
        f"val_dir_acc={val_dir_acc:.3f} val_mae={val_mae*10_000:.2f}bps (best_epoch={best_epoch})"
    )
    return model, metrics, {
        "val_pred_raw": val_pred_raw,
        "yva_raw": yva_raw,
        "target_std": target_std,
    }


def evaluate_ensemble(
    xgb_model,
    splits: list[dict[str, np.ndarray]],
    lstm_eval: dict,
) -> dict:
    """Evaluate the combined 0.55 XGB + 0.45 LSTM ensemble on the exact aligned validation bars."""
    # Align tabular validation bars with LSTM sequence end bars (index SEQ_LEN - 1 .. end)
    X_va_aligned = np.concatenate([s["X_va"][SEQ_LEN - 1 :] for s in splits], axis=0)
    y_cls_aligned = np.concatenate([s["y_cls_va"][SEQ_LEN - 1 :] for s in splits], axis=0)

    xgb_probs = np.clip(xgb_model.predict_proba(X_va_aligned)[:, 1], 0.02, 0.98)
    scale = max(lstm_eval["target_std"] * 2.0, 1e-4)
    lstm_probs = 0.5 + np.tanh(lstm_eval["val_pred_raw"] / scale) * 0.45

    ens_probs = np.clip(0.55 * xgb_probs + 0.45 * lstm_probs, 0.02, 0.98)
    ens_acc = float(np.mean((ens_probs >= 0.5) == y_cls_aligned))
    ens_auc = float(roc_auc_score(y_cls_aligned, ens_probs)) if len(np.unique(y_cls_aligned)) > 1 else 0.5

    # High-confidence subset (|P(up) - 0.5| >= 0.05)
    hi_mask = np.abs(ens_probs - 0.5) >= 0.05
    hi_acc = float(np.mean((ens_probs[hi_mask] >= 0.5) == y_cls_aligned[hi_mask])) if np.any(hi_mask) else None

    print(
        f"[train] Ensemble (0.55 XGB + 0.45 LSTM) | "
        f"val_acc={ens_acc:.3f} val_auc={ens_auc:.3f} "
        + (f"hi_conf_acc={hi_acc:.3f} ({int(np.sum(hi_mask))}/{len(y_cls_aligned)} bars)" if hi_acc is not None else "")
    )
    return {
        "val_accuracy": round(ens_acc, 4),
        "val_auc": round(ens_auc, 4),
        "high_conf_accuracy": round(hi_acc, 4) if hi_acc is not None else None,
        "high_conf_bars": int(np.sum(hi_mask)),
        "total_eval_bars": int(len(y_cls_aligned)),
    }


async def main(
    symbols: list[str],
    timeframe: str,
    bars: int,
    epochs: int,
    source: str,
    model_dir: str,
):
    tf_model_dir = os.path.join(model_dir, timeframe) if os.path.basename(model_dir) != timeframe else model_dir
    print("=" * 64)
    print(f"  NeuroTrade ML Training Pipeline")
    print(f"  Symbols   : {', '.join(symbols)}")
    print(f"  Timeframe : {timeframe} | Target bars/symbol: {bars}")
    print(f"  Features  : {N_FEATURES} ({', '.join(FEATURE_COLS)})")
    print(f"  Model dir : {tf_model_dir}")
    print("=" * 64)

    splits: list[dict[str, np.ndarray]] = []
    bars_per_symbol: dict[str, int] = {}

    for sym in symbols:
        df = await fetch_long_history(sym, bars=bars, timeframe=timeframe, source=source)
        try:
            ts_store.upsert_df(sym, timeframe, df)
        except Exception:
            pass
        bars_per_symbol[sym] = len(df)
        splits.append(prepare_symbol_split(df))

    X_tr = np.concatenate([s["X_tr"] for s in splits], axis=0)
    y_cls_tr = np.concatenate([s["y_cls_tr"] for s in splits], axis=0)
    X_va = np.concatenate([s["X_va"] for s in splits], axis=0)
    y_cls_va = np.concatenate([s["y_cls_va"] for s in splits], axis=0)

    print(
        f"[train] Dataset ready | train_bars={len(X_tr)} val_bars={len(X_va)} "
        f"(warmup={WARMUP_BARS}, purge_gap={SEQ_LEN})"
    )

    xgb_model, xgb_metrics = train_xgb(X_tr, y_cls_tr, X_va, y_cls_va, tf_model_dir)
    _, lstm_metrics, lstm_eval = train_lstm(splits, tf_model_dir, epochs=epochs)
    ens_metrics = evaluate_ensemble(xgb_model, splits, lstm_eval)

    metadata = {
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "symbols": symbols,
        "timeframe": timeframe,
        "bars_per_symbol": bars_per_symbol,
        "train_bars": int(len(X_tr)),
        "val_bars": int(len(X_va)),
        "feature_cols": list(FEATURE_COLS),
        "seq_len": SEQ_LEN,
        "warmup_bars": WARMUP_BARS,
        "xgb": xgb_metrics,
        "lstm": lstm_metrics,
        "ensemble": ens_metrics,
    }
    meta_path = os.path.join(tf_model_dir, "metadata.json")
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(metadata, fh, indent=2)
    print(f"[train] Metadata saved → {meta_path}")
    print("[train] Top XGBoost feature importances:")
    for k, v in sorted(xgb_metrics["feature_importance"].items(), key=lambda kv: -kv[1]):
        print(f"    {k:12s} : {v:.4f}")
    return metadata


async def train_many(
    symbols: list[str],
    timeframes: list[str],
    bars: int,
    epochs: int,
    source: str,
    model_dir: str,
):
    results = {}
    for tf in timeframes:
        try:
            results[tf] = await main(symbols, tf, bars, epochs, source, model_dir)
        except Exception as e:
            print(f"[train] FAILED for timeframe {tf}: {e}")
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Train NeuroTrade XGBoost + LSTM ML ensemble (single or multi-timeframe)")
    p.add_argument("--symbol", default=None, help="Single symbol (legacy flag, e.g. BTC/USDT)")
    p.add_argument(
        "--symbols",
        default=None,
        help="Comma-separated symbols (default: config symbols BTC/USDT,ETH/USDT,SOL/USDT)",
    )
    p.add_argument("--timeframe", default=cfg.timeframe, help=f"Single timeframe (default: {cfg.timeframe})")
    p.add_argument(
        "--timeframes",
        default=None,
        help="Comma-separated timeframes to train sequentially (e.g. 1m,5m,15m,1h,4h,1d)",
    )
    p.add_argument(
        "--all-timeframes",
        action="store_true",
        help=f"Train all supported timeframes ({','.join(SUPPORTED_TIMEFRAMES)})",
    )
    p.add_argument("--bars", type=int, default=3000, help="Historical bars to fetch per symbol")
    p.add_argument("--epochs", type=int, default=60, help="Max LSTM training epochs (with early stopping)")
    p.add_argument(
        "--source",
        choices=["auto", "bitget", "yfinance"],
        default="auto",
        help="Historical OHLCV source",
    )
    p.add_argument("--model-dir", default=cfg.model_dir, help="Base output directory for trained models")
    args = p.parse_args()

    if args.symbols:
        sym_list = [s.strip() for s in args.symbols.split(",") if s.strip()]
    elif args.symbol:
        sym_list = [args.symbol.strip()]
    else:
        sym_list = list(cfg.symbols)

    if args.all_timeframes:
        tf_list = list(SUPPORTED_TIMEFRAMES)
    elif args.timeframes:
        tf_list = [t.strip() for t in args.timeframes.split(",") if t.strip()]
    else:
        tf_list = [args.timeframe]

    asyncio.run(
        train_many(
            symbols=sym_list,
            timeframes=tf_list,
            bars=args.bars,
            epochs=args.epochs,
            source=args.source,
            model_dir=args.model_dir,
        )
    )
