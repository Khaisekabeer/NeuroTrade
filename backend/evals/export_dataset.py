r"""Export the exact training dataset so you can inspect it row by row.

  backend\.venv\Scripts\python backend\evals\export_dataset.py --timeframe 15m
  backend\.venv\Scripts\python backend\evals\export_dataset.py --timeframe 15m --source binance --bars 35000

One CSV per symbol in backend/reports/datasets/. Each row is one candle:
  candle      ts, open, high, low, close, volume
  features    the 9 inputs the model sees (FEATURE_COLS)
  next-bar    next_return, label_nextbar (1 = next close higher)   <- what train.py uses today
  barrier     stop_pct, target_pct, long_outcome/short_outcome (+1 target, -1 stop, 0 timeout),
              long_ret/short_ret, long_bars/short_bars, barrier_class (1 long wins, 2 short wins, 0 neither)
  in_training True only for rows the models may train on (warm-up done, no gaps, label known)
Open in Excel, or in VS Code with the "Data Wrangler" or "Rainbow CSV" extension.
"""
from __future__ import annotations
import argparse, asyncio, os, sys
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import pandas as pd
from model_check import TF_MS, fetch_ex, load_store
from services.ml.labels import barrier_labels
from services.ml.ml_agent import FEATURE_COLS, WARMUP_BARS, build_features


def build_rows(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    df = df.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    feats = build_features(df)[FEATURE_COLS]
    nxt = df["close"].astype(float).pct_change().shift(-1)
    contiguous = (df["ts"].shift(-1) - df["ts"]) == pd.Timedelta(milliseconds=TF_MS[tf])
    lab = barrier_labels(df, tf)
    out = pd.concat([df[["ts", "open", "high", "low", "close", "volume"]], feats.round(6)], axis=1)
    out["next_return"] = nxt.round(6)
    out["label_nextbar"] = (nxt > 0).astype("Int8").where(nxt.notna())
    out = pd.concat([out, lab.round(6)], axis=1)
    ok = nxt.notna() & contiguous & lab["barrier_valid"]
    ok.iloc[:WARMUP_BARS] = False
    out["in_training"] = ok
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeframe", default="15m", choices=list(TF_MS))
    ap.add_argument("--symbols", default="BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT")
    ap.add_argument("--source", default="store", choices=["store", "okx", "binance", "bitget"])
    ap.add_argument("--bars", type=int, default=20000)
    a = ap.parse_args()
    out_dir = os.path.join(BACKEND, "reports", "datasets")
    os.makedirs(out_dir, exist_ok=True)
    for s in [x.strip() for x in a.symbols.split(",") if x.strip()]:
        df = load_store(s, a.timeframe) if a.source == "store" else asyncio.run(fetch_ex(a.source, s, a.timeframe, a.bars))
        if len(df) < WARMUP_BARS + 50:
            print(f"  {s}: {len(df)} bars, skipped")
            continue
        rows = build_rows(df, a.timeframe)
        path = os.path.join(out_dir, f"{s.replace('/', '')}_{a.timeframe}_{a.source}.csv")
        rows.to_csv(path, index=False)
        t = rows[rows.in_training]
        c = t["barrier_class"].value_counts(normalize=True)
        print(f"  {s}: {len(rows)} rows, {len(t)} usable | next-bar up {t.label_nextbar.mean():.1%} | "
              f"long wins {c.get(1, 0):.1%}, short wins {c.get(2, 0):.1%}, neither {c.get(0, 0):.1%}  -> {path}")


if __name__ == "__main__":
    main()
