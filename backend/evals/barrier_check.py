r"""Step 1 test: do barrier labels give a model that makes money after fees?

  backend\.venv\Scripts\python backend\evals\barrier_check.py --timeframe 15m --source binance --bars 35000

Two XGBoost models per fold: P(long hits target before stop) and P(short hits target before stop).
Walk-forward, purge gap = label horizon, early stopping on the last 15% of each training window.
The entry threshold is picked on that early-stopping slice (top 10% of its scores), never on test bars.
Trading is simulated like the engine: one position per symbol, held until its stop, target or timeout.
"""
from __future__ import annotations
import argparse, asyncio, os, sys, warnings
warnings.filterwarnings("ignore")
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score
from model_check import TF_MS, block_ci, fetch_ex, fit_xgb, load_store
from services.ml.labels import HORIZON_BARS, barrier_labels
from services.ml.ml_agent import FEATURE_COLS, SEQ_LEN, WARMUP_BARS, build_features

RNG = np.random.default_rng(11)


def prepare(df, tf):
    df = df.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    X = build_features(df)[FEATURE_COLS].values.astype(np.float32)
    lab = barrier_labels(df, tf)
    ok = lab["barrier_valid"].values.copy()
    ok[:WARMUP_BARS] = False
    cols = ["long_outcome", "short_outcome", "long_ret", "short_ret", "long_bars", "short_bars"]
    return X[ok], {c: lab[c].values[ok] for c in cols}


def simulate(pl, ps, L, thr_l, thr_s, fee):
    """One position at a time: enter when a score clears its threshold, hold to exit."""
    t, rets, n = 0, [], len(pl)
    while t < n:
        go_l, go_s = pl[t] > thr_l, ps[t] > thr_s
        if go_l and (not go_s or pl[t] - thr_l >= ps[t] - thr_s):
            rets.append(L["long_ret"][t] - 2 * fee); t += int(L["long_bars"][t])
        elif go_s:
            rets.append(L["short_ret"][t] - 2 * fee); t += int(L["short_bars"][t])
        else:
            t += 1
    return np.array(rets)


def random_trades(L, k, fee, reps=200):
    """Same number of trades at random bars, random side: what luck alone looks like."""
    n, outs = len(L["long_ret"]), []
    for _ in range(reps):
        idx = np.sort(RNG.choice(n, size=min(k, n), replace=False))
        side = RNG.random(len(idx)) < 0.5
        outs.append(np.where(side, L["long_ret"][idx], L["short_ret"][idx]).sum() - 2 * fee * len(idx))
    return np.array(outs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeframe", default="15m", choices=list(TF_MS))
    ap.add_argument("--symbols", default="BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT")
    ap.add_argument("--source", default="store", choices=["store", "okx", "binance", "bitget"])
    ap.add_argument("--bars", type=int, default=20000)
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--fee", type=float, default=0.0006)
    ap.add_argument("--top", type=float, default=0.10, help="enter on the top X share of scores")
    a = ap.parse_args()
    tf, H = a.timeframe, HORIZON_BARS.get(a.timeframe, 32)
    purge = max(SEQ_LEN, H)

    data = {}
    for s in [x.strip() for x in a.symbols.split(",") if x.strip()]:
        df = load_store(s, tf) if a.source == "store" else asyncio.run(fetch_ex(a.source, s, tf, a.bars))
        if len(df) >= WARMUP_BARS + H + 300:
            data[s] = prepare(df, tf)
        print(f"  {s}: {len(df)} bars{'' if s in data else ' (skipped)'}")

    yl_all, yh_all, pl_all, ps_all, rows = [], [], [], [], []
    for i in range(a.folds):
        tr, es, te = [], [], []
        for s, (X, L) in data.items():
            n = len(X)
            e = np.linspace(n * 0.4, n, a.folds + 1).astype(int)
            tr_end, es0 = e[i] - purge, int((e[i] - purge) * 0.85)
            if es0 - purge < 300 or e[i + 1] - e[i] < 50:
                continue
            tr.append((X[: es0 - purge], {k: v[: es0 - purge] for k, v in L.items()}))
            es.append((X[es0:tr_end], {k: v[es0:tr_end] for k, v in L.items()}))
            te.append((s, X[e[i]: e[i + 1]], {k: v[e[i]: e[i + 1]] for k, v in L.items()}))
        if not te:
            continue
        cx = lambda parts: np.concatenate([p[0] for p in parts])
        cy = lambda parts, key: (np.concatenate([p[1][key] for p in parts]) == 1).astype(int)
        mL = fit_xgb(cx(tr), cy(tr, "long_outcome"), cx(es), cy(es, "long_outcome"))
        mS = fit_xgb(cx(tr), cy(tr, "short_outcome"), cx(es), cy(es, "short_outcome"))
        thr_l = np.quantile(mL.predict_proba(cx(es))[:, 1], 1 - a.top)
        thr_s = np.quantile(mS.predict_proba(cx(es))[:, 1], 1 - a.top)
        fold_rets, fold_rand = [], []
        for s, X, L in te:
            pl, ps = mL.predict_proba(X)[:, 1], mS.predict_proba(X)[:, 1]
            yl_all.append((L["long_outcome"] == 1).astype(int)); yh_all.append((L["short_outcome"] == 1).astype(int))
            pl_all.append(pl); ps_all.append(ps)
            r = simulate(pl, ps, L, thr_l, thr_s, a.fee)
            fold_rets.append(r)
            fold_rand.append(random_trades(L, len(r), a.fee) if len(r) else np.zeros(200))
        r = np.concatenate(fold_rets) if fold_rets else np.array([])
        rand = np.sum(fold_rand, axis=0)
        rows.append({"fold": i + 1, "trades": len(r), "win rate": (r > 0).mean() if len(r) else np.nan,
                     "avg trade %": r.mean() * 100 if len(r) else np.nan, "total %": r.sum() * 100,
                     "random median %": np.median(rand) * 100, "beats random": (rand < r.sum()).mean()})

    yl, yh, pl, ps = (np.concatenate(v) for v in (yl_all, yh_all, pl_all, ps_all))
    res = pd.DataFrame(rows)
    aucL, aucS = roc_auc_score(yl, pl), roc_auc_score(yh, ps)
    ciL, ciS = block_ci(yl, pl), block_ci(yh, ps)
    pd.set_option("display.width", 160)
    print(f"\nBarrier labels, {tf}, horizon {H} bars, fee {a.fee:.2%}/side, enter on top {a.top:.0%} of scores")
    print(f"  base rates      long wins {yl.mean():.1%}   short wins {yh.mean():.1%}")
    print(f"  long model  AUC {aucL:.3f}  (95% {ciL[0]:.3f}-{ciL[1]:.3f})")
    print(f"  short model AUC {aucS:.3f}  (95% {ciS[0]:.3f}-{ciS[1]:.3f})\n")
    print(res.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    tot = res["total %"].sum()
    print(f"\n  Total after fees: {tot:+.1f}% over {int(res.trades.sum())} trades, "
          f"{int((res['total %'] > 0).sum())}/{len(res)} folds profitable, "
          f"beats random in {int((res['beats random'] > 0.95).sum())}/{len(res)} folds (at 95%)")


if __name__ == "__main__":
    main()
