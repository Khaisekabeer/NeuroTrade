"""Unit tests for the 100% Dynamic Portfolio Optimizer (Yahoo Finance + Connected Exchanges)."""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.portfolio import market_sources, optimizer


def _run_coro(coro):
    """Step an async coroutine without needing an OS selector socketpair."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


async def _run_tests():
    # 1. Confirm zero hardcoded symbol/preset tables exist on optimizer
    assert not hasattr(optimizer, "PRESETS"), "Hardcoded PRESETS must not exist"
    assert not hasattr(optimizer, "POPULAR_TICKERS"), "Hardcoded POPULAR_TICKERS must not exist"
    print("[PASS] test_no_hardcoded_catalog | PRESETS & POPULAR_TICKERS removed")

    # 2. Confirm dynamic sources include auto, yfinance, and registered exchanges
    src_info = optimizer.get_available_sources()
    src_ids = {s["id"] for s in src_info["sources"]}
    assert "auto" in src_ids and "yfinance" in src_ids and "bitget" in src_ids, src_ids
    print(f"[PASS] test_dynamic_sources | sources={sorted(src_ids)}")

    # 3. Confirm dynamic optimization works across all 4 quantitative methods with mocked live data
    rng = np.random.default_rng(42)
    dates = pd.date_range("2025-01-01", periods=260, freq="B")
    p_a = 100.0 * np.cumprod(1.0 + rng.normal(0.0008, 0.014, size=len(dates)))
    p_b = 500.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.011, size=len(dates)))
    p_c = 50.0 * np.cumprod(1.0 + rng.normal(0.0012, 0.022, size=len(dates)))
    p_bench = 20000.0 * np.cumprod(1.0 + rng.normal(0.0006, 0.010, size=len(dates)))

    closes_df = pd.DataFrame({"ASSET_A": p_a, "ASSET_B": p_b, "ASSET_C": p_c}, index=dates)
    bench_series = pd.Series(p_bench, index=dates, name="LIVE_IDX")

    orig_fetch = market_sources.fetch_aligned_closes
    orig_rf = market_sources.get_live_risk_free_rate

    async def _fake_fetch(symbols, period="1y", source="auto", benchmark=None):
        return {
            "closes": closes_df,
            "benchmarkSeries": bench_series,
            "benchmarkSymbol": "LIVE_IDX",
            "benchmarkName": "Live Market Index",
            "benchmarkSource": "yfinance",
            "symbolSources": {"ASSET_A": "yfinance", "ASSET_B": "yfinance", "ASSET_C": "bitget"},
            "symbolMeta": {
                "ASSET_A": {"symbol": "ASSET_A", "name": "Asset A Corp", "currency": "INR", "assetClass": "EQUITY"},
                "ASSET_B": {"symbol": "ASSET_B", "name": "Asset B Ltd", "currency": "INR", "assetClass": "EQUITY"},
                "ASSET_C": {"symbol": "ASSET_C", "name": "Asset C Token", "currency": "USDT", "assetClass": "CRYPTO"},
            },
        }

    async def _fake_rf():
        return (0.0432, "Yahoo Finance Live (Mock Treasury)")

    market_sources.fetch_aligned_closes = _fake_fetch
    market_sources.get_live_risk_free_rate = _fake_rf
    try:
        for method in ("markowitz_shrunk", "min_var", "inv_vol", "hrp"):
            res = await optimizer.optimize_portfolio(
                symbols=["ASSET_A", "ASSET_B", "ASSET_C"],
                method=method,
                period="1y",
                capital=250_000.0,
                max_weight=0.55,
                source="auto",
            )
            total_w = sum(a["weight"] for a in res["allocations"])
            assert abs(total_w - 1.0) < 0.01, f"{method}: weights sum={total_w}"
            assert res["riskFreeRate"] == 0.0432
            assert res["riskFreeSource"] == "Yahoo Finance Live (Mock Treasury)"
            assert res["currency"] == "INR"
            assert set(res["dataSources"]) == {"bitget", "yfinance"}
            assert res["benchmarkSymbol"] == "LIVE_IDX"
            assert res["summary"]["benchmarkReturn"] is not None
            assert res["tradingDaysPerYear"] == 252
            print(
                f"[PASS] test_optimize_{method} | Sharpe={res['summary']['sharpeRatio']:.2f} "
                f"sources={res['dataSources']} currency={res['currency']} rf={res['riskFreeRate']}"
            )
    finally:
        market_sources.fetch_aligned_closes = orig_fetch
        market_sources.get_live_risk_free_rate = orig_rf

    # 4. Confirm crypto 7-day calendar density dynamically resolves to 365 days/yr
    crypto_dates = pd.date_range("2025-01-01", periods=365, freq="D")
    crypto_df = pd.DataFrame(
        {"COIN1/USDT": np.linspace(100, 150, 365), "COIN2/USDT": np.linspace(50, 80, 365)},
        index=crypto_dates,
    )
    ann = optimizer._infer_trading_days_per_year(
        crypto_df,
        {"COIN1/USDT": {"assetClass": "CRYPTO"}, "COIN2/USDT": {"assetClass": "CRYPTO"}},
    )
    assert ann == 365, f"Expected 365 for crypto, got {ann}"
    print("[PASS] test_dynamic_annualization_crypto | ann=365")

    print("ALL DYNAMIC PORTFOLIO OPTIMIZER TESTS PASSED!")


if __name__ == "__main__":
    _run_coro(_run_tests())
