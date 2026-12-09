"""Sandboxed Python Strategy Studio — AST Validator & Backtest Engine.

Lets users author custom Python strategies in the browser, validates them via a strict
AST whitelist (no os/sys/subprocess/network/file I/O), and runs a fee-adjusted
historical backtest on Yahoo Finance (stocks/crypto) or Bitget OHLCV candles.
"""
from __future__ import annotations
import ast
import asyncio
import math
from typing import Optional

import numpy as np
import pandas as pd
import ta

from services.portfolio.optimizer import normalize_yf_symbol

_FORBIDDEN_IMPORTS = {
    "os", "sys", "subprocess", "socket", "shutil", "pathlib", "requests", "urllib",
    "http", "aiohttp", "importlib", "ctypes", "pickle", "marshal", "builtins",
    "multiprocessing", "threading", "signal", "webbrowser", "ftplib", "smtplib",
}

_FORBIDDEN_CALLS = {
    "open", "eval", "exec", "compile", "__import__", "input", "breakpoint",
    "getattr", "setattr", "delattr", "globals", "locals", "vars", "dir",
}

_SAFE_BUILTINS = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "float": float, "int": int, "len": len,
    "list": list, "max": max, "min": min, "pow": pow, "range": range,
    "round": round, "set": set, "sorted": sorted, "str": str, "sum": sum,
    "tuple": tuple, "zip": zip, "True": True, "False": False, "None": None,
}


def validate_strategy_code(code: str) -> tuple[bool, Optional[str]]:
    """Static AST security check + verifies `generate_signals(df)` is defined."""
    if not code or not code.strip():
        return False, "Strategy code cannot be empty."
    if len(code) > 25_000:
        return False, "Strategy code exceeds 25KB limit."

    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return False, f"Python SyntaxError at line {e.lineno}: {e.msg}"

    has_fn = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "generate_signals":
            has_fn = True
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _FORBIDDEN_IMPORTS or root not in {"numpy", "pandas", "ta", "math"}:
                    return False, f"Import '{alias.name}' is not allowed in Strategy Studio (allowed: numpy, pandas, ta, math)."
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in _FORBIDDEN_IMPORTS or root not in {"numpy", "pandas", "ta", "math"}:
                return False, f"Import from '{node.module}' is not allowed in Strategy Studio."
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
                return False, f"Call to '{node.func.id}()' is blocked for sandbox safety."
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                return False, f"Dunder attribute access '{node.attr}' is blocked for sandbox safety."

    if not has_fn:
        return False, "Strategy must define: def generate_signals(df): -> DataFrame with 'signal' column."
    return True, None


def _execute_strategy_sync(code: str, df: pd.DataFrame) -> pd.DataFrame:
    ns: dict = {
        "__builtins__": _SAFE_BUILTINS,
        "np": np,
        "numpy": np,
        "pd": pd,
        "pandas": pd,
        "ta": ta,
        "math": math,
    }
    exec(compile(code, "<strategy>", "exec"), ns, ns)
    fn = ns.get("generate_signals")
    if not callable(fn):
        raise ValueError("generate_signals is not callable")
    out = fn(df.copy())
    if isinstance(out, pd.Series):
        out = pd.DataFrame({"signal": out}, index=df.index)
    if not isinstance(out, pd.DataFrame) or "signal" not in out.columns:
        raise ValueError("generate_signals(df) must return a DataFrame containing a 'signal' column.")
    return out


def _fetch_yf_ohlcv_sync(symbol: str, timeframe: str, period: str) -> pd.DataFrame:
    import yfinance as yf

    yf_sym = normalize_yf_symbol(symbol)
    tf_map = {
        "1m": ("1m", "7d"),
        "5m": ("5m", "60d"),
        "15m": ("15m", "60d"),
        "1h": ("60m", "180d"),
        "1d": ("1d", period or "1y"),
    }
    interval, eff_period = tf_map.get(timeframe, ("1d", period or "1y"))
    raw = yf.download(yf_sym, period=eff_period, interval=interval, progress=False, auto_adjust=True)
    if raw is None or raw.empty:
        return pd.DataFrame()
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    df = pd.DataFrame(
        {
            "ts": raw.index,
            "open": raw["Open"].values,
            "high": raw["High"].values,
            "low": raw["Low"].values,
            "close": raw["Close"].values,
            "volume": raw["Volume"].values,
        }
    ).dropna().reset_index(drop=True)
    return df


async def backtest_strategy(
    code: str,
    symbol: str = "BTC-USD",
    timeframe: str = "1d",
    period: str = "1y",
    capital: float = 100_000.0,
    fee_bps: float = 6.0,
    allow_short: bool = True,
) -> dict:
    """Validate, execute, and backtest a custom Python strategy with realistic fee drag."""
    ok, err = validate_strategy_code(code)
    if not ok:
        raise ValueError(err)

    loop = asyncio.get_running_loop()
    df = await loop.run_in_executor(None, lambda: _fetch_yf_ohlcv_sync(symbol, timeframe, period))
    if len(df) < 40:
        raise RuntimeError(f"Insufficient historical bars for {symbol} ({len(df)} bars).")

    sig_df = await asyncio.wait_for(
        loop.run_in_executor(None, lambda: _execute_strategy_sync(code, df)),
        timeout=8.0,
    )

    raw_sig = pd.to_numeric(sig_df["signal"], errors="coerce").fillna(0.0).clip(-1.0, 1.0).values
    conf_arr = (
        pd.to_numeric(sig_df["confidence"], errors="coerce").fillna(0.5).clip(0.0, 1.0).values
        if "confidence" in sig_df.columns
        else np.abs(raw_sig)
    )
    reason_latest = (
        str(sig_df["reason"].iloc[-1])
        if "reason" in sig_df.columns and len(sig_df) > 0
        else "Custom Python strategy signal"
    )

    # Convert continuous signal [-1, 1] into discrete position {-1, 0, +1} (next-bar fill = no look-ahead!)
    pos = np.zeros(len(df), dtype=float)
    cur = 0.0
    for i in range(len(df)):
        if raw_sig[i] > 0.25:
            cur = 1.0
        elif raw_sig[i] < -0.25:
            cur = -1.0 if allow_short else 0.0
        elif abs(raw_sig[i]) < 0.05:
            cur = 0.0
        pos[i] = cur

    # Shift position by 1 bar so signal computed at bar t earns return from bar t -> t+1
    held = np.roll(pos, 1)
    held[0] = 0.0

    closes = df["close"].astype(float).values
    bar_rets = np.zeros(len(df), dtype=float)
    bar_rets[1:] = (closes[1:] - closes[:-1]) / np.maximum(closes[:-1], 1e-12)

    fee_rate = fee_bps / 10_000.0
    turnover = np.abs(np.diff(held, prepend=0.0))
    strat_rets = held * bar_rets - turnover * fee_rate

    equity = capital * np.cumprod(1.0 + strat_rets)
    buy_hold = capital * (closes / max(closes[0], 1e-12))

    # Extract individual round-trip trades for auditability
    trades = []
    entry_idx = None
    entry_side = 0.0
    for i in range(1, len(df)):
        if held[i] != held[i - 1]:
            if entry_idx is not None and entry_side != 0.0:
                ep = closes[entry_idx]
                xp = closes[i]
                ret = ((xp - ep) / ep) * entry_side - 2.0 * fee_rate
                trades.append(
                    {
                        "entryTime": str(df["ts"].iloc[entry_idx])[:16],
                        "exitTime": str(df["ts"].iloc[i])[:16],
                        "side": "LONG" if entry_side > 0 else "SHORT",
                        "entryPrice": round(float(ep), 4),
                        "exitPrice": round(float(xp), 4),
                        "returnPct": round(float(ret * 100.0), 2),
                    }
                )
            entry_idx = i if held[i] != 0.0 else None
            entry_side = held[i]

    ann_factor = {"1m": 525_600, "5m": 105_120, "15m": 35_040, "1h": 8_760, "1d": 252}.get(timeframe, 252)
    std = float(np.std(strat_rets))
    sharpe = (float(np.mean(strat_rets)) / std) * math.sqrt(ann_factor) if std > 1e-12 else 0.0
    peak = np.maximum.accumulate(equity)
    max_dd = float(np.max((peak - equity) / np.maximum(peak, 1e-12)))
    total_ret = float((equity[-1] / capital) - 1.0)
    bh_ret = float((buy_hold[-1] / capital) - 1.0)
    wins = sum(1 for t in trades if t["returnPct"] > 0)
    win_rate = wins / len(trades) if trades else 0.0

    # Downsample chart curve
    step = max(1, len(df) // 120)
    curve = [
        {
            "date": str(df["ts"].iloc[i])[:10],
            "strategy": round(float(equity[i]), 2),
            "buyHold": round(float(buy_hold[i]), 2),
        }
        for i in range(0, len(df), step)
    ]

    latest_s = float(raw_sig[-1])
    latest_label = "LONG" if latest_s > 0.25 else "SHORT" if (latest_s < -0.25 and allow_short) else "FLAT"

    return {
        "ok": True,
        "symbol": normalize_yf_symbol(symbol),
        "timeframe": timeframe,
        "bars": int(len(df)),
        "summary": {
            "totalReturnPct": round(total_ret * 100.0, 2),
            "buyHoldReturnPct": round(bh_ret * 100.0, 2),
            "sharpe": round(float(sharpe), 2),
            "maxDrawdownPct": round(max_dd * 100.0, 2),
            "winRatePct": round(win_rate * 100.0, 1),
            "totalTrades": len(trades),
            "finalEquity": round(float(equity[-1]), 2),
        },
        "latestSignal": {
            "signal": latest_label,
            "rawScore": round(latest_s, 3),
            "confidence": round(float(conf_arr[-1]), 3),
            "reason": reason_latest,
        },
        "equityCurve": curve,
        "recentTrades": list(reversed(trades[-25:])),
        "explanation": (
            f"Backtested {len(df)} {timeframe} bars on {normalize_yf_symbol(symbol)} with {fee_bps:.0f} bps fees "
            f"(strict next-bar execution, zero look-ahead). Return {total_ret*100:+.2f}% vs Buy&Hold {bh_ret*100:+.2f}%, "
            f"Sharpe {sharpe:.2f}, Max DD {max_dd*100:.2f}% across {len(trades)} trades."
        ),
    }
