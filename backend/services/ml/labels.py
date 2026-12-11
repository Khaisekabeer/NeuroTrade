"""Barrier labels: if the engine opened a trade at bar t, would it hit the target or the stop first?

Matches services/trade/engine.py:
  stop   = max(ATR% * cfg.atr_stop_mult, TIMEFRAME_PROFILES[tf]["min_stop_pct"])
  target = stop * cfg.atr_target_mult
Entry is the close of bar t; bars t+1 .. t+H are scanned. If one bar touches both the
stop and the target we can't know which came first, so we count it as a stop (pessimistic).
If neither is hit within H bars the trade times out at the close of bar t+H.

class: 1 = long wins (long target first), 2 = short wins, 0 = neither.
A bar is invalid (valid=False) if ATR isn't warmed up, the window runs past the data,
or any candle inside the window is missing.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
import ta

from shared.config import TIMEFRAME_PROFILES, cfg

HORIZON_BARS = {"1m": 60, "5m": 48, "15m": 32, "1h": 24, "4h": 18, "1d": 10}
TF_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def barrier_labels(df: pd.DataFrame, tf: str, horizon: int | None = None) -> pd.DataFrame:
    H = horizon or HORIZON_BARS.get(tf, 32)
    close, high, low = (df[c].astype(float).values for c in ("close", "high", "low"))
    n = len(df)
    atr = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=14).average_true_range().values
    floor = float(TIMEFRAME_PROFILES.get(tf, {}).get("min_stop_pct", 0.004))
    stop = np.maximum(atr / close * cfg.atr_stop_mult, floor)
    target = stop * cfg.atr_target_mult

    def ahead(a, h):                      # a[t+h], NaN past the end
        out = np.full(n, np.nan)
        out[: n - h] = a[h:]
        return out

    res = {}
    for side, sgn in (("long", 1), ("short", -1)):
        tp = close * (1 + sgn * target)
        sl = close * (1 - sgn * stop)
        outcome = np.zeros(n, dtype=np.int8)        # +1 target, -1 stop, 0 timeout
        bars = np.full(n, H, dtype=np.int32)
        done = np.zeros(n, dtype=bool)
        for h in range(1, H + 1):
            hi, lo = ahead(high, h), ahead(low, h)
            hit_sl = (lo <= sl) if sgn == 1 else (hi >= sl)
            hit_tp = (hi >= tp) if sgn == 1 else (lo <= tp)
            new_sl = ~done & hit_sl                  # stop wins ties (pessimistic)
            new_tp = ~done & ~hit_sl & hit_tp
            outcome[new_sl], outcome[new_tp] = -1, 1
            bars[new_sl | new_tp] = h
            done |= new_sl | new_tp
        timeout_ret = sgn * (ahead(close, H) / close - 1)
        ret = np.where(outcome == 1, target, np.where(outcome == -1, -stop, timeout_ret))
        res[f"{side}_outcome"], res[f"{side}_ret"], res[f"{side}_bars"] = outcome, ret, bars

    step = TF_MS.get(tf)
    ts_ms = pd.to_datetime(df["ts"], utc=True).dt.as_unit("ns").astype("int64").values // 1_000_000
    gap = np.r_[0, (np.diff(ts_ms) != step).astype(int)] if step else np.zeros(n, int)
    G = np.cumsum(gap)
    gap_in_window = np.full(n, True)
    gap_in_window[: n - H] = (G[H:] - G[: n - H]) > 0
    valid = np.isfinite(atr) & (atr > 0) & ~gap_in_window
    valid[n - H:] = False

    cls = np.where(res["long_outcome"] == 1, 1, np.where(res["short_outcome"] == 1, 2, 0))
    out = pd.DataFrame({"stop_pct": stop, "target_pct": target, "barrier_class": cls, **res, "barrier_valid": valid},
                       index=df.index)
    return out
