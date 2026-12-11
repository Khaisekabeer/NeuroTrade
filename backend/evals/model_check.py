r"""Model tightness check + data/label EDA, in one HTML report.

  backend\.venv\Scripts\python backend\evals\model_check.py --timeframe 15m
  backend\.venv\Scripts\python backend\evals\model_check.py --timeframe 15m --source okx --bars 20000

--source store reads backend/data/ohlcv_store.db (what training uses).
--source okx|binance|bitget pulls public candles into memory (nothing is written to the store).
Writes backend/reports/model_check_<tf>.html and prints a PASS/WARN/FAIL scorecard.

Every model is tested walk-forward: trained only on the past, early-stopped on a
slice of that past, and scored on later bars it never touched.
"""
from __future__ import annotations
import argparse, asyncio, html, json, os, sys, time, warnings
warnings.filterwarnings("ignore")
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from services.ml.ml_agent import FEATURE_COLS, SEQ_LEN, WARMUP_BARS, build_features

TF_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}
RNG = np.random.default_rng(7)


# ── data ──────────────────────────────────────────────────────────────────────
def load_store(sym, tf):
    from shared.timeseries_store import ts_store
    return ts_store.read_latest(sym, tf, limit=10_000_000)


async def fetch_ex(ex_id, sym, tf, bars):
    import ccxt.async_support as ccxt
    ex, step, rows = getattr(ccxt, ex_id)({"enableRateLimit": True, "timeout": 30000}), TF_MS[tf], []
    try:
        since = int(time.time() * 1000) - bars * step
        while since < time.time() * 1000 - step:
            chunk = await ex.fetch_ohlcv(sym, tf, since=since, limit=1000)
            if not chunk or chunk[-1][0] + step <= since:
                break
            rows += chunk
            since = chunk[-1][0] + step
    finally:
        await ex.close()
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).drop_duplicates("ts")
    df["ts"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df.sort_values("ts").reset_index(drop=True)


def health(df, tf):
    step = pd.Timedelta(milliseconds=TF_MS[tf])
    d = df["ts"].diff().dropna()
    big = d[d > step]
    eps = 1e-7
    bad = ((df.high < df.low) | (df.close > df.high * (1 + eps)) | (df.close < df.low * (1 - eps))
           | (df.open > df.high * (1 + eps)) | (df.open < df.low * (1 - eps))).sum()
    r = df["close"].pct_change().dropna()
    z = (r - r.mean()) / (r.std() or 1)
    return {"bars": len(df), "from": str(df.ts.iloc[0])[:16], "to": str(df.ts.iloc[-1])[:16],
            "gaps": len(big), "missing_bars": int((big / step - 1).sum()),
            "duplicates": int(df.ts.duplicated().sum()), "bad_ohlc": int(bad),
            "zero_volume": int((df.volume <= 0).sum()), "spikes_10sd": int((z.abs() > 10).sum())}


def dataset(df, tf):
    """Features at bar t, label = return from t to t+1. Drops warm-up and any bar whose
    next bar is missing (a label across a gap would be a multi-bar return)."""
    f = build_features(df)
    nxt = df["close"].astype(float).pct_change().shift(-1)
    contiguous = (df["ts"].shift(-1) - df["ts"]) == pd.Timedelta(milliseconds=TF_MS[tf])
    m = nxt.notna() & np.isfinite(nxt) & contiguous
    m.iloc[:WARMUP_BARS] = False
    return f.loc[m, FEATURE_COLS].values.astype(np.float32), nxt[m].values.astype(float)


def lookahead_gap(df, n=12):
    """Features at bar t must not change when future bars are removed."""
    if len(df) < WARMUP_BARS + 20:
        return float("nan")
    full = build_features(df)[FEATURE_COLS]
    worst = 0.0
    for t in RNG.integers(WARMUP_BARS + 5, len(df) - 2, size=n):
        part = build_features(df.iloc[: t + 1])[FEATURE_COLS].iloc[-1].values
        worst = max(worst, float(np.nanmax(np.abs(part - full.iloc[t].values))))
    return worst


# ── models ────────────────────────────────────────────────────────────────────
def fit_xgb(X, y, Xes, yes, shuffle=False):
    if shuffle:
        y = RNG.permutation(y)
    spw = float((y == 0).sum() / max((y == 1).sum(), 1))   # same as train.py
    m = xgb.XGBClassifier(n_estimators=400, max_depth=4, learning_rate=0.03, subsample=0.8,
                          colsample_bytree=0.8, min_child_weight=5, reg_alpha=0.1, reg_lambda=1.0,
                          scale_pos_weight=spw, eval_metric="logloss", early_stopping_rounds=30,
                          random_state=42, n_jobs=-1, verbosity=0)
    m.fit(X, y, eval_set=[(Xes, yes)], verbose=False)
    return m


def walk_forward(data, k, purge):
    """data: {sym: (X, r)}. Returns pooled out-of-sample predictions with fold/segment ids."""
    out = {key: [] for key in ("y", "r", "xgb", "lr", "mom", "base", "shuf", "fold", "seg")}
    seg = 0
    for i in range(k):
        tr, es, te = [], [], []
        for X, r in data.values():
            n = len(X)
            e = np.linspace(n * 0.4, n, k + 1).astype(int)
            tr_end, te0, te1 = e[i] - purge, e[i], e[i + 1]
            es0 = int(tr_end * 0.85)
            if es0 - purge < 200 or te1 - te0 < 20:
                continue
            tr.append((X[: es0 - purge], r[: es0 - purge]))
            es.append((X[es0:tr_end], r[es0:tr_end]))
            te.append((X[te0:te1], r[te0:te1]))
        if not te:
            continue
        cat = lambda parts, j: np.concatenate([p[j] for p in parts])
        Xtr, rtr, Xes, res_, Xte = cat(tr, 0), cat(tr, 1), cat(es, 0), cat(es, 1), cat(te, 0)
        ytr, yes = (rtr > 0).astype(int), (res_ > 0).astype(int)
        mx = fit_xgb(Xtr, ytr, Xes, yes)
        ms = fit_xgb(Xtr, ytr, Xes, yes, shuffle=True)
        lr = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000, C=0.1)).fit(Xtr, ytr)
        ret3 = Xte[:, FEATURE_COLS.index("return_3")]
        out["xgb"].append(mx.predict_proba(Xte)[:, 1])
        out["shuf"].append(ms.predict_proba(Xte)[:, 1])
        out["lr"].append(lr.predict_proba(Xte)[:, 1])
        out["mom"].append(np.clip(0.5 + np.tanh(ret3 / 3 * 50) * 0.3, 0.02, 0.98))
        out["base"].append(np.full(len(Xte), ytr.mean()))
        rte = cat(te, 1)
        out["r"].append(rte)
        out["y"].append((rte > 0).astype(int))
        out["fold"].append(np.full(len(Xte), i + 1))
        out["seg"].append(np.concatenate([np.full(len(p[0]), seg + j) for j, p in enumerate(te)]))
        seg += len(te)
    return {key: np.concatenate(v) if v else np.array([]) for key, v in out.items()}


def block_ci(y, p, block=50, reps=300):
    n = len(y)
    starts, nb, aucs = np.arange(max(1, n - block + 1)), max(1, n // block), []
    for _ in range(reps):
        idx = np.concatenate([np.arange(s, min(s + block, n)) for s in RNG.choice(starts, nb)])
        if y[idx].min() != y[idx].max():
            aucs.append(roc_auc_score(y[idx], p[idx]))
    return np.percentile(aucs, [2.5, 97.5]) if aucs else (np.nan, np.nan)


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    ph, d = k / n, 1 + z * z / n
    c, h = (ph + z * z / (2 * n)) / d, z * np.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def pnl(p, r, seg, fee, hi=0.55, lo=0.45):
    pos = np.where(p > hi, 1, np.where(p < lo, -1, 0))
    prev = np.concatenate([[0], pos[:-1]])
    prev[np.r_[True, seg[1:] != seg[:-1]]] = 0          # flat at start of each segment
    changes = np.abs(pos - prev)
    return pos * r - changes * fee, int((changes > 0).sum())


# ── html ──────────────────────────────────────────────────────────────────────
def table(rows, cols=None):
    if not rows:
        return "<p>none</p>"
    cols = cols or list(rows[0])
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(fmt(r.get(c)))}</td>" for c in cols) + "</tr>" for r in rows)
    return f"<div class=s><table><tr>{head}</tr>{body}</table></div>"


def fmt(v):
    if isinstance(v, (float, np.floating)):
        return "–" if np.isnan(v) else f"{v:.4f}" if abs(v) < 10 else f"{v:,.1f}"
    return str(v)


def hist_svg(r, fee):
    s = r.std() or 1e-9
    lim = 4 * s
    counts, edges = np.histogram(np.clip(r, -lim, lim), bins=60, range=(-lim, lim))
    W, H, mx = 600, 160, counts.max() or 1
    x = lambda v: (v + lim) / (2 * lim) * W
    band = f'<rect x="{x(-2*fee):.1f}" y="0" width="{x(2*fee)-x(-2*fee):.1f}" height="{H}" class=band />'
    bars = "".join(f'<rect x="{x(edges[i]):.1f}" y="{H - c / mx * (H-14):.1f}" width="{W/60-1:.1f}" '
                   f'height="{c / mx * (H-14):.1f}" class=bar />' for i, c in enumerate(counts))
    return (f'<svg viewBox="0 0 {W} {H+18}" class=fig>{band}{bars}'
            f'<text x="0" y="{H+14}">{-lim*1e4:.0f} bps</text><text x="{W/2}" y="{H+14}" text-anchor=middle>0</text>'
            f'<text x="{W}" y="{H+14}" text-anchor=end>+{lim*1e4:.0f} bps</text></svg>')


def calib_rows(p, y):
    rows = []
    for lo_, hi_ in [(0, .45), (.45, .48), (.48, .5), (.5, .52), (.52, .55), (.55, 1.01)]:
        m = (p >= lo_) & (p < hi_)
        n = int(m.sum())
        rows.append({"predicted P(up)": f"{lo_:.2f}–{min(hi_,1):.2f}", "bars": n,
                     "avg predicted": float(p[m].mean()) if n else np.nan,
                     "actual up rate": float(y[m].mean()) if n else np.nan})
    return rows


# ── main ──────────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeframe", default="15m", choices=list(TF_MS))
    ap.add_argument("--symbols", default="BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT")
    ap.add_argument("--source", default="store", choices=["store", "okx", "binance", "bitget"])
    ap.add_argument("--bars", type=int, default=20000, help="bars per symbol for exchange sources")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--fee", type=float, default=0.0006, help="per side")
    a = ap.parse_args()
    tf, syms = a.timeframe, [s.strip() for s in a.symbols.split(",") if s.strip()]

    dfs = {}
    for s in syms:
        df = load_store(s, tf) if a.source == "store" else asyncio.run(fetch_ex(a.source, s, tf, a.bars))
        if len(df) >= WARMUP_BARS + 300:
            dfs[s] = df.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
        print(f"  {s}: {len(df)} bars{'' if s in dfs else '  (skipped: too few)'}")
    if not dfs:
        sys.exit("No symbol has enough bars. Try --source okx.")

    hl = [{"symbol": s, **health(df, tf)} for s, df in dfs.items()]
    data = {s: dataset(df, tf) for s, df in dfs.items()}
    look = max(lookahead_gap(df) for df in dfs.values())

    # labels
    r_all = np.concatenate([r for _, r in data.values()])
    lab = []
    for s, (_, r) in data.items():
        lab.append({"symbol": s, "labelled bars": len(r), "up share": float((r > 0).mean()),
                    "std (bps)": float(r.std() * 1e4), "|move| < fees share": float((np.abs(r) < 2 * a.fee).mean()),
                    "lag-1 autocorr": float(pd.Series(r).autocorr(1))})
    noise = float((np.abs(r_all) < 2 * a.fee).mean())

    # features
    feat = []
    for j, c in enumerate(FEATURE_COLS):
        X = np.concatenate([x[:, j] for x, _ in data.values()])
        ic = pd.Series(X).corr(pd.Series(r_all), method="spearman")
        n = len(X); half = n // 2
        drift = (X[half:].mean() - X[:half].mean()) / (X[:half].std() or 1)
        feat.append({"feature": c, "rank corr with next return": float(ic), "drift (later vs earlier half, in sd)": float(drift)})

    # walk-forward
    wf = walk_forward(data, a.folds, purge=SEQ_LEN)
    if len(wf["y"]) == 0:
        sys.exit("Not enough bars for walk-forward folds. Try --source okx --bars 20000.")
    y, r, seg = wf["y"], wf["r"], wf["seg"]
    models, perf = {"XGBoost (repo settings)": "xgb", "Logistic regression": "lr",
                    "3-bar momentum": "mom", "Always base rate": "base"}, []
    for name, key in models.items():
        p = np.clip(wf[key], 1e-4, 1 - 1e-4)
        per_fold = [roc_auc_score(y[wf["fold"] == f], p[wf["fold"] == f]) for f in np.unique(wf["fold"])
                    if len(np.unique(y[wf["fold"] == f])) > 1]
        lo, hi = block_ci(y, p) if key != "base" else (0.5, 0.5)
        pl, trades = pnl(p, r, seg, a.fee)
        fold_pl = [pl[wf["fold"] == f].sum() for f in np.unique(wf["fold"])]
        conf = np.abs(p - 0.5) > 0.05
        k = int(((p > 0.5) == y)[conf].sum())
        clo, chi = wilson(k, int(conf.sum()))
        perf.append({"model": name, "AUC": roc_auc_score(y, p) if key != "base" else 0.5,
                     "AUC 95% low": lo, "AUC 95% high": hi, "worst fold AUC": min(per_fold) if per_fold else np.nan,
                     "log loss": log_loss(y, p), "confident bars": int(conf.sum()),
                     "confident acc": k / conf.sum() if conf.sum() else np.nan, "conf acc 95% low": clo,
                     "return after fees (%)": float(pl.sum() * 100), "trades": trades,
                     "profitable folds": f"{sum(x > 0 for x in fold_pl)}/{len(fold_pl)}"})
    P = {row["model"]: row for row in perf}
    X_, L_, B_ = P["XGBoost (repo settings)"], P["Logistic regression"], P["Always base rate"]
    shuf_auc = roc_auc_score(y, wf["shuf"])
    meta_path = os.path.join(BACKEND, "models", "saved", tf, "metadata.json")
    reported = json.load(open(meta_path)).get("xgb", {}).get("val_auc") if os.path.exists(meta_path) else None

    # scorecard
    tot = lambda key: sum(h[key] for h in hl)
    chk = []
    add = lambda st, name, why: chk.append({"status": st, "check": name, "detail": why})
    add("PASS" if tot("gaps") + tot("duplicates") + tot("bad_ohlc") == 0 else "WARN", "Data is clean",
        f"{tot('gaps')} gaps ({tot('missing_bars')} missing bars), {tot('duplicates')} duplicates, {tot('bad_ohlc')} broken OHLC rows")
    add("PASS" if len(y) >= 5000 else "WARN", "Enough test data",
        f"{len(y)} out-of-sample bars; below ~5,000 the confidence range is too wide to trust")
    add("PASS" if look < 1e-6 else "FAIL", "Features never see the future",
        f"max change when future bars are removed: {look:.2e}")
    add("PASS" if abs(shuf_auc - 0.5) < 0.03 else "FAIL", "Shuffled labels score ~0.5",
        f"AUC with shuffled training labels = {shuf_auc:.3f} (above ~0.53 means leakage)")
    add("PASS" if X_["AUC 95% low"] > 0.5 else "FAIL", "XGBoost has a real edge",
        f"AUC {X_['AUC']:.3f}, 95% range {X_['AUC 95% low']:.3f}–{X_['AUC 95% high']:.3f}")
    add("PASS" if X_["AUC"] > L_["AUC"] + 0.005 else "WARN", "XGBoost beats a simpler model",
        f"XGBoost {X_['AUC']:.3f} vs logistic regression {L_['AUC']:.3f}")
    add("PASS" if X_["log loss"] < B_["log loss"] else "WARN", "Probabilities are honest",
        f"log loss {X_['log loss']:.4f} vs {B_['log loss']:.4f} for always-base-rate (lower is better)")
    add("PASS" if noise < 0.5 else "WARN", "Labels are bigger than fees",
        f"{noise:.0%} of next-bar moves are smaller than a round-trip fee ({2*a.fee:.2%})")
    add("PASS" if X_["return after fees (%)"] > 0 else "FAIL", "Profitable after fees",
        f"{X_['return after fees (%)']:+.1f}% summed over test bars, {X_['trades']} trades, {X_['profitable folds']} folds profitable")
    if reported is not None:
        add("PASS" if reported - X_["AUC"] <= 0.01 else "WARN", "Saved model's score is honest",
            f"metadata.json says val_auc {reported:.3f}; walk-forward gives {X_['AUC']:.3f}")

    print(f"\nScorecard — {tf}, source={a.source}")
    for c in chk:
        print(f"  [{c['status']}] {c['check']}: {c['detail']}")

    css = """:root{color-scheme:light dark;--bg:light-dark(#fff,#0d1416);--ink:light-dark(#14161a,#e4eaea);
--mute:light-dark(#5b6168,#9aa6a8);--rule:light-dark(#d9dcdf,#26343a);--teal:light-dark(#0b5d63,#5cc0c6);
--band:light-dark(#fbeceb,#3a1a17)}body{margin:0;padding:24px max(4vw,16px);background:var(--bg);color:var(--ink);
font:15px/1.5 system-ui,sans-serif;max-width:1200px}h1{font-size:28px;margin:0 0 4px}h2{font-size:20px;margin:32px 0 8px}
p{color:var(--mute);max-width:75ch}.s{overflow-x:auto}table{border-collapse:collapse;font-size:13.5px;
font-variant-numeric:tabular-nums}th{text-align:left;border-bottom:2px solid var(--ink);padding:6px 12px 6px 0}
td{border-bottom:1px solid var(--rule);padding:6px 12px 6px 0;white-space:nowrap}.PASS{color:var(--teal);font-weight:700}
.WARN{color:#b7791f;font-weight:700}.FAIL{color:#c0392b;font-weight:700}.fig{width:100%;max-width:640px}
.bar{fill:var(--teal)}.band{fill:var(--band)}text{font-size:11px;fill:var(--mute)}"""
    sc = "".join(f"<tr><td class={c['status']}>{c['status']}</td><td>{html.escape(c['check'])}</td>"
                 f"<td style='white-space:normal'>{html.escape(c['detail'])}</td></tr>" for c in chk)
    doc = f"""<!DOCTYPE html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Model check {tf}</title><style>{css}</style></head><body>
<h1>Model check · {tf} · {a.source}</h1><p>Generated {time.strftime('%Y-%m-%d %H:%M')}. Walk-forward with {a.folds} folds,
purge gap {SEQ_LEN} bars, early stopping on the last 15% of each training window, fee {a.fee:.2%} per side.</p>
<h2>Scorecard</h2><div class=s><table><tr><th>Status</th><th>Check</th><th>Detail</th></tr>{sc}</table></div>
<h2>1 · Data health</h2><p>Gaps mean missing candles. Features and labels across a gap are wrong, so labels that span one are dropped.</p>{table(hl)}
<h2>2 · Labels</h2><p>Label = 1 if the next bar closes higher. The shaded band is the round-trip fee: moves inside it are coin flips you pay to trade.
Negative lag-1 autocorrelation means moves tend to reverse; positive means they continue.</p>
{hist_svg(r_all, a.fee)}{table(lab)}
<h2>3 · Features</h2><p>Rank correlation with the next return is each feature's raw predictive power (|0.02| is already meaningful at this horizon).
Drift above ~0.5 sd means the feature behaves differently later on, so the model may go stale.</p>{table(feat)}
<h2>4 · Models, scored only on unseen future bars</h2><p>AUC 0.5 is a coin flip. The 95% range comes from a block bootstrap, so it respects
that neighbouring bars are related. "Confident" means P(up) above 0.55 or below 0.45.</p>{table(perf)}
<h2>5 · Calibration of XGBoost</h2><p>When the model says 0.55, the actual up rate should be about 0.55. If they differ, the confidence you trade on is wrong.</p>
{table(calib_rows(np.clip(wf['xgb'],1e-4,1-1e-4), y))}</body></html>"""
    out_dir = os.path.join(BACKEND, "reports")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"model_check_{tf}_{a.source}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"\nReport: {path}")


if __name__ == "__main__":
    main()
