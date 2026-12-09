"""Universal Dynamic Portfolio Optimizer (Yahoo Finance + Connected Exchanges).

Zero hardcoded symbols, presets, benchmarks, or risk-free rates:
  - Live asset discovery, symbol search, benchmarks, and Treasury risk-free yields
    come dynamically from Yahoo Finance (`yfinance`) and/or any connected/added
    exchange (Bitget, Binance, Bybit, etc. via CCXT) plus the active watchlist.
  - Implements 4 explainable quantitative allocation models using Ledoit-Wolf
    shrinkage to prevent covariance matrix inversion blowups:
      1. markowitz_shrunk — Max Sharpe Ratio (Mean-Variance with Ledoit-Wolf shrunk Sigma)
      2. min_var          — Global Minimum Variance (lowest volatility portfolio)
      3. inv_vol          — Inverse Volatility weighting (w_i ~ 1 / sigma_i)
      4. hrp              — Hierarchical Risk Parity (Ward clustering + recursive bisection)
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import linkage
from scipy.optimize import minimize
from scipy.spatial.distance import squareform
from sklearn.covariance import LedoitWolf

from services.portfolio import market_sources

# Re-export dynamic discovery helpers for router & callers
discover_universe = market_sources.discover_universe
search_symbols = market_sources.search_symbols
get_available_sources = market_sources.get_available_sources
get_live_risk_free_rate = market_sources.get_live_risk_free_rate
normalize_yf_symbol = market_sources.normalize_for_yfinance


def _clean_symbol(sym: str) -> str:
    return sym.strip().upper()


def _infer_trading_days_per_year(
    closes: pd.DataFrame,
    symbol_meta: dict[str, dict],
) -> int:
    """Dynamically determine annualization factor from asset metadata and observed bar density."""
    metas = [symbol_meta.get(s, {}) for s in closes.columns]
    asset_classes = {str(m.get("assetClass") or "").upper() for m in metas if m.get("assetClass")}
    if asset_classes and asset_classes.issubset({"CRYPTO", "CRYPTOCURRENCY"}):
        return 365

    # Also infer directly from observed timestamp density (7-day crypto markets have >300 bars/yr)
    if len(closes.index) >= 30:
        span_days = max((closes.index[-1] - closes.index[0]).days, 1)
        bars_per_year = (len(closes.index) / span_days) * 365.25
        if bars_per_year >= 305:
            return 365
    return 252


def _infer_basket_currency(available: list[str], symbol_meta: dict[str, dict]) -> str:
    """Determine portfolio display currency dynamically from fetched asset metadata."""
    normalized: list[str] = []
    for sym in available:
        ccy = str(symbol_meta.get(sym, {}).get("currency") or "").upper().strip()
        if ccy in ("USDT", "USDC", "BUSD", "FDUSD", "USDE"):
            ccy = "USD"
        if ccy:
            normalized.append(ccy)
    if not normalized:
        return "USD"
    unique = set(normalized)
    if len(unique) == 1:
        return normalized[0]
    # Mixed-currency basket: pick dominant currency for display while exposing per-asset currencies
    return max(unique, key=normalized.count)


def _inv_vol_weights(cov: np.ndarray, min_w: float, max_w: float) -> np.ndarray:
    vols = np.sqrt(np.maximum(np.diag(cov), 1e-12))
    w = 1.0 / vols
    w = w / w.sum()
    return _project_box_simplex(w, min_w, max_w)


def _project_box_simplex(w: np.ndarray, lo: float, hi: float) -> np.ndarray:
    w = np.clip(w, lo, hi)
    for _ in range(50):
        diff = 1.0 - w.sum()
        if abs(diff) < 1e-9:
            break
        free = (w > lo + 1e-9) if diff < 0 else (w < hi - 1e-9)
        if not np.any(free):
            break
        w[free] += diff / np.sum(free)
        w = np.clip(w, lo, hi)
    return w / max(w.sum(), 1e-12)


def _min_var_weights(cov: np.ndarray, min_w: float, max_w: float) -> np.ndarray:
    n = cov.shape[0]
    w0 = np.full(n, 1.0 / n)
    bounds = [(min_w, max_w)] * n
    cons = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0}]
    res = minimize(lambda w: float(w @ cov @ w), w0, method="SLSQP", bounds=bounds, constraints=cons)
    w = res.x if res.success else _inv_vol_weights(cov, min_w, max_w)
    return _project_box_simplex(w, min_w, max_w)


def _max_sharpe_weights(mu: np.ndarray, cov: np.ndarray, rf: float, min_w: float, max_w: float) -> np.ndarray:
    n = cov.shape[0]
    w0 = np.full(n, 1.0 / n)
    bounds = [(min_w, max_w)] * n
    cons = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0}]

    def neg_sharpe(w: np.ndarray) -> float:
        ret = float(w @ mu)
        vol = math.sqrt(max(float(w @ cov @ w), 1e-12))
        return -(ret - rf) / vol

    res = minimize(neg_sharpe, w0, method="SLSQP", bounds=bounds, constraints=cons)
    w = res.x if res.success else _inv_vol_weights(cov, min_w, max_w)
    return _project_box_simplex(w, min_w, max_w)


def _get_quasi_diag(link: np.ndarray) -> list[int]:
    link = link.astype(int)
    sort_ix = pd.Series([link[-1, 0], link[-1, 1]])
    num_items = link[-1, 3]
    while sort_ix.max() >= num_items:
        sort_ix.index = range(0, sort_ix.shape[0] * 2, 2)
        df0 = sort_ix[sort_ix >= num_items]
        i = df0.index
        j = df0.values - num_items
        sort_ix[i] = link[j, 0]
        df0 = pd.Series(link[j, 1], index=i + 1)
        sort_ix = pd.concat([sort_ix, df0]).sort_index()
        sort_ix.index = range(sort_ix.shape[0])
    return sort_ix.tolist()


def _hrp_weights(cov: np.ndarray, corr: np.ndarray, min_w: float, max_w: float) -> np.ndarray:
    """Hierarchical Risk Parity (Lopez de Prado) — allocates via clustering without inverting Sigma."""
    n = cov.shape[0]
    if n <= 2:
        return _inv_vol_weights(cov, min_w, max_w)

    dist = np.sqrt(np.clip(0.5 * (1.0 - corr), 0.0, 1.0))
    np.fill_diagonal(dist, 0.0)
    condensed = squareform(dist, checks=False)
    link = linkage(condensed, method="ward")
    sort_ix = _get_quasi_diag(link)

    w = pd.Series(1.0, index=sort_ix)
    clusters = [sort_ix]
    while clusters:
        next_clusters = []
        for c in clusters:
            if len(c) <= 1:
                continue
            mid = len(c) // 2
            c0, c1 = c[:mid], c[mid:]
            next_clusters.extend([c0, c1])

            def cluster_var(idx: list[int]) -> float:
                sub = cov[np.ix_(idx, idx)]
                ivp = 1.0 / np.maximum(np.diag(sub), 1e-12)
                ivp /= ivp.sum()
                return float(ivp @ sub @ ivp)

            v0, v1 = cluster_var(c0), cluster_var(c1)
            alpha = 1.0 - v0 / max(v0 + v1, 1e-12)
            w[c0] *= alpha
            w[c1] *= 1.0 - alpha
        clusters = next_clusters

    arr = np.array([w[i] for i in range(n)], dtype=float)
    return _project_box_simplex(arr / max(arr.sum(), 1e-12), min_w, max_w)


def _max_drawdown(equity: np.ndarray) -> float:
    peak = np.maximum.accumulate(equity)
    dd = (peak - equity) / np.maximum(peak, 1e-12)
    return float(np.max(dd)) if len(dd) else 0.0


async def optimize_portfolio(
    symbols: list[str],
    method: str = "markowitz_shrunk",
    period: str = "1y",
    capital: float = 100_000.0,
    max_weight: float = 0.45,
    min_weight: float = 0.0,
    risk_free_rate: Optional[float] = None,
    benchmark: Optional[str] = None,
    source: str = "auto",
) -> dict:
    """Download live price history from Yahoo Finance and/or connected exchanges, optimize, backtest, and explain."""
    clean_syms: list[str] = []
    for s in symbols:
        ns = _clean_symbol(s)
        if ns and ns not in clean_syms:
            clean_syms.append(ns)
    if len(clean_syms) < 2:
        raise ValueError("Select at least 2 symbols to run portfolio optimization.")

    # Resolve risk-free rate dynamically from Yahoo Finance if not explicitly provided
    if risk_free_rate is None:
        rf_val, rf_source = await market_sources.get_live_risk_free_rate()
    else:
        rf_val = float(risk_free_rate)
        rf_source = "User Specified"

    # Fetch aligned daily close series from Yahoo Finance and/or connected CCXT exchange
    bundle = await market_sources.fetch_aligned_closes(
        symbols=clean_syms,
        period=period,
        source=source,
        benchmark=benchmark,
    )
    closes_all: pd.DataFrame = bundle["closes"]
    symbol_sources: dict[str, str] = bundle["symbolSources"]
    symbol_meta: dict[str, dict] = bundle["symbolMeta"]
    bench = bundle.get("benchmarkSymbol")
    bench_name = bundle.get("benchmarkName")
    bench_series: Optional[pd.Series] = bundle.get("benchmarkSeries")
    bench_source = bundle.get("benchmarkSource")

    if closes_all.empty:
        raise RuntimeError(
            f"No historical price data returned from {source} for the selected symbols."
        )

    available = [s for s in clean_syms if s in closes_all.columns]
    dropped = [s for s in clean_syms if s not in available]
    if len(available) < 2:
        raise RuntimeError(
            f"Only {len(available)} symbol(s) returned valid price history (dropped: {dropped})."
        )

    closes = closes_all[available]
    rets = closes.pct_change().dropna()
    if len(rets) < 20:
        raise RuntimeError(
            f"Insufficient overlapping trading days ({len(rets)} < 20). Try a longer lookback period."
        )

    ann = _infer_trading_days_per_year(closes, symbol_meta)
    currency = _infer_basket_currency(available, symbol_meta)
    used_sources = sorted({symbol_sources.get(s, "yfinance") for s in available})

    mu = rets.mean().values * ann
    # Ledoit-Wolf shrinkage covariance (prevents ill-conditioned matrix blowup)
    lw = LedoitWolf().fit(rets.values)
    cov_shrunk = lw.covariance_ * ann
    corr_df = rets.corr().fillna(0.0)
    corr_mat = corr_df.values

    n = len(available)
    eff_max = max(max_weight, 1.0 / n + 0.01)
    eff_min = min(min_weight, 1.0 / n - 0.001) if min_weight > 0 else 0.0

    m = method.lower().strip()
    if m == "min_var":
        weights = _min_var_weights(cov_shrunk, eff_min, eff_max)
        method_label = "Minimum Variance (Ledoit-Wolf)"
    elif m == "inv_vol":
        weights = _inv_vol_weights(cov_shrunk, eff_min, eff_max)
        method_label = "Inverse Volatility"
    elif m == "hrp":
        weights = _hrp_weights(cov_shrunk, corr_mat, eff_min, eff_max)
        method_label = "Hierarchical Risk Parity (HRP)"
    else:
        m = "markowitz_shrunk"
        weights = _max_sharpe_weights(mu, cov_shrunk, rf_val, eff_min, eff_max)
        method_label = "Max Sharpe (Ledoit-Wolf Markowitz)"

    # Portfolio metrics
    port_ret = float(weights @ mu)
    port_var = max(float(weights @ cov_shrunk @ weights), 1e-12)
    port_vol = math.sqrt(port_var)
    port_sharpe = (port_ret - rf_val) / port_vol

    # Marginal risk contribution % per asset: w_i * (Sigma @ w)_i / (w^T Sigma w)
    sigma_w = cov_shrunk @ weights
    mrc = (weights * sigma_w) / port_var

    # Historical daily backtest equity curves (Optimized vs Equal-Weight vs Dynamic Benchmark)
    opt_daily = rets.values @ weights
    eq_weights = np.full(n, 1.0 / n)
    eq_daily = rets.values @ eq_weights

    opt_curve = capital * np.cumprod(1.0 + opt_daily)
    eq_curve = capital * np.cumprod(1.0 + eq_daily)
    opt_dd = _max_drawdown(opt_curve)
    eq_dd = _max_drawdown(eq_curve)
    eq_ret = float(eq_weights @ mu)
    eq_vol = math.sqrt(max(float(eq_weights @ cov_shrunk @ eq_weights), 1e-12))
    eq_sharpe = (eq_ret - rf_val) / eq_vol

    bench_curve = None
    bench_total_ret = None
    if bench_series is not None and not bench_series.empty:
        aligned_b = bench_series.reindex(closes.index).ffill().bfill()
        if aligned_b.notna().sum() >= 2:
            b_rets = aligned_b.pct_change().loc[rets.index].fillna(0.0).values
            bench_curve = capital * np.cumprod(1.0 + b_rets)
            bench_total_ret = float((bench_curve[-1] / capital) - 1.0)

    # Downsample equity curve to at most ~120 points for fast crisp charts
    step = max(1, len(rets) // 120)
    dates = [d.strftime("%Y-%m-%d") for d in rets.index]
    equity_series = []
    for i in range(0, len(rets), step):
        pt = {
            "date": dates[i],
            "optimized": round(float(opt_curve[i]), 2),
            "equalWeight": round(float(eq_curve[i]), 2),
        }
        if bench_curve is not None:
            pt["benchmark"] = round(float(bench_curve[i]), 2)
        equity_series.append(pt)
    if (len(rets) - 1) % step != 0:
        i = len(rets) - 1
        pt = {
            "date": dates[i],
            "optimized": round(float(opt_curve[i]), 2),
            "equalWeight": round(float(eq_curve[i]), 2),
        }
        if bench_curve is not None:
            pt["benchmark"] = round(float(bench_curve[i]), 2)
        equity_series.append(pt)

    # Per-asset explainability + live metadata
    allocations = []
    for idx, sym in enumerate(available):
        w = float(weights[idx])
        ann_r = float(mu[idx])
        ann_v = math.sqrt(max(float(cov_shrunk[idx, idx]), 1e-12))
        rc = float(mrc[idx])
        avg_corr = float((np.sum(corr_mat[idx]) - 1.0) / max(n - 1, 1))
        capped = w >= eff_max - 0.005
        if w < 0.005:
            reason = f"0% weight — dominated by better return/risk peers (ann ret {ann_r*100:+.1f}%, vol {ann_v*100:.1f}%)"
        elif capped:
            reason = f"Hit max cap ({eff_max*100:.0f}%) — strong risk-adjusted return ({ann_r*100:+.1f}% / {ann_v*100:.1f}% vol); contributes {rc*100:.1f}% of risk"
        else:
            div_note = "low" if avg_corr < 0.45 else "moderate" if avg_corr < 0.7 else "high"
            reason = (
                f"{div_note.capitalize()} avg corr ({avg_corr:.2f}), vol {ann_v*100:.1f}%, "
                f"ann ret {ann_r*100:+.1f}% → contributes {rc*100:.1f}% of portfolio risk"
            )
        meta = symbol_meta.get(sym, {})
        allocations.append(
            {
                "symbol": sym,
                "name": meta.get("name", sym),
                "assetClass": meta.get("assetClass", ""),
                "currency": meta.get("currency", currency),
                "dataSource": symbol_sources.get(sym, "yfinance"),
                "weight": round(w, 4),
                "allocatedAmount": round(w * capital, 2),
                "lastPrice": round(float(closes[sym].iloc[-1]), 4),
                "estShares": round((w * capital) / max(float(closes[sym].iloc[-1]), 1e-9), 4),
                "annualReturn": round(ann_r, 4),
                "annualVolatility": round(ann_v, 4),
                "avgCorrelation": round(avg_corr, 3),
                "riskContribution": round(rc, 4),
                "reason": reason,
            }
        )
    allocations.sort(key=lambda x: -x["weight"])

    src_label = " + ".join("MARKET FEED" if s == "yfinance" else s.upper() for s in used_sources)
    explanation = (
        f"{method_label} across {n} live assets ({src_label}) over {len(rets)} trading days "
        f"(ann={ann}d, Ledoit-Wolf shrinkage α={lw.shrinkage_:.2f}, rf={rf_val*100:.2f}%). "
        f"Expected annual return {port_ret*100:+.1f}% at {port_vol*100:.1f}% volatility (Sharpe {port_sharpe:.2f}) "
        f"vs Equal-Weight Sharpe {eq_sharpe:.2f} (max DD {opt_dd*100:.1f}% vs {eq_dd*100:.1f}%)."
    )

    return {
        "method": m,
        "methodLabel": method_label,
        "period": period,
        "capital": capital,
        "currency": currency,
        "tradingDays": int(len(rets)),
        "tradingDaysPerYear": ann,
        "shrinkageAlpha": round(float(lw.shrinkage_), 4),
        "riskFreeRate": round(rf_val, 5),
        "riskFreeSource": rf_source,
        "dataSources": used_sources,
        "requestedSource": source,
        "benchmarkSymbol": bench or "",
        "benchmarkName": bench_name or bench or "",
        "benchmarkSource": bench_source or "",
        "droppedSymbols": dropped,
        "summary": {
            "expectedReturn": round(port_ret, 4),
            "expectedVolatility": round(port_vol, 4),
            "sharpeRatio": round(port_sharpe, 3),
            "maxDrawdown": round(opt_dd, 4),
            "totalBacktestReturn": round(float((opt_curve[-1] / capital) - 1.0), 4),
            "equalWeightSharpe": round(eq_sharpe, 3),
            "equalWeightReturn": round(float((eq_curve[-1] / capital) - 1.0), 4),
            "benchmarkReturn": round(bench_total_ret, 4) if bench_total_ret is not None else None,
        },
        "allocations": allocations,
        "correlationMatrix": {
            "symbols": available,
            "values": [[round(float(corr_mat[i, j]), 2) for j in range(n)] for i in range(n)],
        },
        "equityCurve": equity_series,
        "explanation": explanation,
    }
