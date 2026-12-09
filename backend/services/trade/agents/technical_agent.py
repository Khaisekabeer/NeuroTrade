"""Technical Agent — Timeframe-Agnostic ATR-Normalized Indicator Engine.

Normalizing MACD histogram and EMA(12/26) spread by ATR(14) makes the signal scale
consistently across ANY timeframe (1m, 5m, 15m, 1h, 4h, 1d) and ANY asset price.
"""
from __future__ import annotations
import math
import pandas as pd
import ta


def _safe(val, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except Exception:
        return default


def compute(df: pd.DataFrame) -> dict:
    """df has columns open/high/low/close/volume. Returns indicator snapshot + signal in [-1, +1]."""
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    vol = df["volume"].astype(float)
    last_close = _safe(close.iloc[-1], 1.0) or 1.0

    rsi = _safe(ta.momentum.RSIIndicator(close, window=14).rsi().iloc[-1], 50.0)
    macd = ta.trend.MACD(close)
    macd_hist = _safe(macd.macd_diff().iloc[-1], 0.0)
    ema_fast = _safe(ta.trend.EMAIndicator(close, window=12).ema_indicator().iloc[-1], last_close)
    ema_slow = _safe(ta.trend.EMAIndicator(close, window=26).ema_indicator().iloc[-1], last_close) or last_close

    bb = ta.volatility.BollingerBands(close, window=20)
    bb_hi = _safe(bb.bollinger_hband().iloc[-1], last_close)
    bb_lo = _safe(bb.bollinger_lband().iloc[-1], last_close)
    bb_range = bb_hi - bb_lo
    pct_b = _safe((last_close - bb_lo) / bb_range, 0.5) if abs(bb_range) > 1e-12 else 0.5

    atr = _safe(ta.volatility.AverageTrueRange(high, low, close, window=14).average_true_range().iloc[-1], 0.0)
    # Use ATR as natural per-timeframe volatility unit (fallback to 0.1% of price if flat)
    vol_unit = max(atr, last_close * 0.001, 1e-9)

    obv = ta.volume.OnBalanceVolumeIndicator(close, vol).on_balance_volume()
    vol_avg = _safe(vol.tail(20).mean(), 1.0) or 1.0
    obv_slope = _safe((obv.iloc[-1] - obv.iloc[-6]) / 5.0, 0.0) if len(obv) >= 6 else 0.0

    # Timeframe-agnostic weighted components (each naturally spans [-1, +1] on 1m..1d!)
    c_rsi = max(-1.0, min(1.0, (rsi - 50.0) / 25.0))
    c_macd = math.tanh((macd_hist / vol_unit) * 1.8)
    c_ema = math.tanh(((ema_fast - ema_slow) / vol_unit) * 0.75)
    c_bb = max(-1.0, min(1.0, (pct_b - 0.5) * 2.0))
    c_obv = math.tanh(obv_slope / (vol_avg + 1e-9))

    s = 0.20 * c_rsi + 0.25 * c_macd + 0.30 * c_ema + 0.15 * c_bb + 0.10 * c_obv
    s = max(-1.0, min(1.0, _safe(s, 0.0)))

    return {
        "signal": float(s),
        "confidence": float(min(1.0, abs(s) * 1.35)),
        "indicators": {
            "rsi": rsi,
            "macd_hist": macd_hist,
            "ema_cross": float(ema_fast - ema_slow),
            "boll_pct_b": pct_b,
            "atr": atr,
            "obv_slope": obv_slope,
            "trend_score": float(s),
        },
        "components": {
            "rsi": round(c_rsi, 3),
            "macd": round(c_macd, 3),
            "ema": round(c_ema, 3),
            "bollinger": round(c_bb, 3),
            "obv": round(c_obv, 3),
        },
        "rationale": f"RSI {rsi:.1f} MACDh {macd_hist:.3f} EMAx {ema_fast - ema_slow:.2f} %B {pct_b:.2f} (ATR-norm)",
    }
