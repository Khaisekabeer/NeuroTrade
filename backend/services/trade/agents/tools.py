"""Agent Tool Registry — Real callable tools for the Tool-Using Orchestrator Agent.

Provides both:
  1. Native Gemini / JSON-Schema `TOOL_DECLARATIONS` so Gemini can autonomously
     invoke tools via Function Calling (`functionCall` / `functionResponse`).
  2. Fast, deterministic async Python executors (`execute_tool`) usable both by
     Gemini's ReAct loop and by our $0 Local Agentic Tool Chain.

Tools registered:
  1. check_higher_timeframe      — Higher-TF trend direction, RSI, EMA spread & ADX chop/trend regime
  2. get_orderbook_liquidity     — Live Bitget bid/ask spread (bps), top-5 depth & orderbook imbalance
  3. check_fee_adjusted_edge     — Compares expected TP target vs round-trip exchange fees + spread
  4. inspect_recent_trade_memory — Queries recent closed trades for win-rate & consecutive loss streaks
  5. search_breaking_news        — Active open-source RSS + SearXNG headline search on demand
"""
from __future__ import annotations
import logging
import math
import time
from typing import Any

import ta

from shared.config import SUPPORTED_TIMEFRAMES, TIMEFRAME_PROFILES, cfg

log = logging.getLogger("agent_tools")

# Map active timeframe → natural confirmation higher timeframe
_HIGHER_TF_MAP: dict[str, str] = {
    "1m": "5m",
    "5m": "15m",
    "15m": "1h",
    "1h": "4h",
    "4h": "1d",
    "1d": "1d",
}


def higher_timeframe_for(tf: str) -> str:
    return _HIGHER_TF_MAP.get(tf, "15m")


# ── Native Gemini Function Declarations (OpenAPI / JSON Schema subset) ────────
TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "check_higher_timeframe",
        "description": (
            "Inspect a higher timeframe (e.g. 5m, 15m, 1h, 4h) to check macro trend alignment "
            "and ADX regime (TRENDING vs CHOPPY) before approving a trade."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "symbol": {"type": "STRING", "description": "Trading pair, e.g. BTC/USDT"},
                "timeframe": {
                    "type": "STRING",
                    "description": "Higher candle interval: 5m, 15m, 1h, 4h, or 1d",
                },
            },
            "required": ["symbol", "timeframe"],
        },
    },
    {
        "name": "get_orderbook_liquidity",
        "description": (
            "Fetch live Bitget order-book bid/ask spread in basis points, top-5 USD depth, "
            "and buy/sell wall imbalance (-1 to +1) to check execution liquidity."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "symbol": {"type": "STRING", "description": "Trading pair, e.g. BTC/USDT"},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "check_fee_adjusted_edge",
        "description": (
            "Calculate whether expected take-profit distance clears round-trip exchange fees "
            "and live bid/ask spread with positive reward-to-cost ratio."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "symbol": {"type": "STRING", "description": "Trading pair, e.g. BTC/USDT"},
                "side": {"type": "STRING", "description": "Proposed side: LONG or SHORT"},
            },
            "required": ["symbol", "side"],
        },
    },
    {
        "name": "inspect_recent_trade_memory",
        "description": (
            "Check recent closed paper/live trade history on this symbol for win rate, "
            "net PnL, and consecutive losing streaks (tilt / chop protection)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "symbol": {"type": "STRING", "description": "Trading pair, e.g. BTC/USDT"},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "search_breaking_news",
        "description": (
            "Search live open-source crypto news feeds and SearXNG for sudden catalysts "
            "(hacks, ETF approvals, rate decisions, liquidations) on this asset."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "symbol": {"type": "STRING", "description": "Trading pair, e.g. BTC/USDT"},
                "query": {"type": "STRING", "description": "Optional specific topic query"},
            },
            "required": ["symbol"],
        },
    },
]


# ── Tool Implementations ──────────────────────────────────────────────────────

async def _tool_check_higher_timeframe(args: dict, ctx: dict) -> dict:
    from services.trade.agents import technical_agent

    symbol = str(args.get("symbol") or ctx["symbol"])
    req_tf = str(args.get("timeframe") or higher_timeframe_for(cfg.timeframe))
    if req_tf not in SUPPORTED_TIMEFRAMES:
        req_tf = higher_timeframe_for(cfg.timeframe)

    client = ctx.get("client")
    if client is None:
        return {"timeframe": req_tf, "error": "exchange client unavailable"}

    df = await client.fetch_ohlcv(symbol, timeframe=req_tf, limit=120)
    if df is None or len(df) < 30:
        return {"timeframe": req_tf, "bars": len(df) if df is not None else 0, "error": "insufficient bars"}

    snap = technical_agent.compute(df)
    adx_val = 20.0
    try:
        adx_series = ta.trend.ADXIndicator(
            df["high"].astype(float), df["low"].astype(float), df["close"].astype(float), window=14
        ).adx()
        raw_adx = float(adx_series.iloc[-1])
        if math.isfinite(raw_adx):
            adx_val = raw_adx
    except Exception:
        pass

    sig = float(snap["signal"])
    direction = "LONG" if sig > 0.12 else "SHORT" if sig < -0.12 else "FLAT"
    regime = "TRENDING" if adx_val >= 22.0 else "CHOPPY"
    return {
        "timeframe": req_tf,
        "direction": direction,
        "signal": round(sig, 3),
        "confidence": round(float(snap["confidence"]), 3),
        "rsi": round(float(snap["indicators"]["rsi"]), 1),
        "adx": round(adx_val, 1),
        "regime": regime,
        "summary": f"{req_tf} {direction} ({sig:+.2f}, RSI {snap['indicators']['rsi']:.0f}, ADX {adx_val:.0f} {regime})",
    }


async def _tool_get_orderbook_liquidity(args: dict, ctx: dict) -> dict:
    symbol = str(args.get("symbol") or ctx["symbol"])
    client = ctx.get("client")
    if client is None:
        return {"symbol": symbol, "spreadBps": 4.0, "imbalance": 0.0, "liquidityGrade": "NORMAL", "summary": "fallback liquidity"}

    ob = await client.fetch_order_book(symbol, limit=10)
    spread = float(ob.get("spreadBps", 4.0))
    imb = float(ob.get("imbalance", 0.0))
    grade = "DEEP" if spread <= 3.0 else "NORMAL" if spread <= 12.0 else "THIN"
    pressure = "BID_HEAVY" if imb > 0.18 else "ASK_HEAVY" if imb < -0.18 else "BALANCED"
    return {
        **ob,
        "liquidityGrade": grade,
        "pressure": pressure,
        "summary": f"spread {spread:.1f}bps ({grade}), imb {imb:+.2f} ({pressure})",
    }


async def _tool_check_fee_adjusted_edge(args: dict, ctx: dict) -> dict:
    symbol = str(args.get("symbol") or ctx["symbol"])
    side = str(args.get("side") or "LONG").upper()
    atr_pct = float(ctx.get("atr_pct", 0.002))
    product = str(ctx.get("product", "futures"))
    spread_bps = float(ctx.get("last_spread_bps", 2.0))

    tf_prof = TIMEFRAME_PROFILES.get(cfg.timeframe, TIMEFRAME_PROFILES["5m"])
    min_stop_floor = float(tf_prof.get("min_stop_pct", 0.004))
    stop_pct = max(atr_pct * cfg.atr_stop_mult, min_stop_floor)
    tp_pct = stop_pct * cfg.atr_target_mult

    # Round-trip taker fee + slippage estimate in bps (Bitget futures ~10 bps RT, spot ~16 bps RT)
    rt_fee_bps = 10.0 if product == "futures" else 16.0
    total_cost_bps = rt_fee_bps + max(spread_bps, 0.5)
    expected_tp_bps = tp_pct * 10_000.0
    expected_sl_bps = stop_pct * 10_000.0
    ratio = expected_tp_bps / max(total_cost_bps, 1.0)
    net_ok = ratio >= 2.0

    return {
        "symbol": symbol,
        "side": side,
        "expectedSlBps": round(expected_sl_bps, 1),
        "expectedTpBps": round(expected_tp_bps, 1),
        "roundTripCostBps": round(total_cost_bps, 1),
        "rewardToCostRatio": round(ratio, 2),
        "netPositiveEdge": net_ok,
        "summary": f"TP +{expected_tp_bps:.0f}bps / SL -{expected_sl_bps:.0f}bps vs cost {total_cost_bps:.1f}bps ({ratio:.1f}x {'OK' if net_ok else 'LOW'})",
    }


async def _tool_inspect_recent_trade_memory(args: dict, ctx: dict) -> dict:
    symbol = str(args.get("symbol") or ctx["symbol"])
    trades = ctx.get("trades") or []
    sym_closed = [t for t in trades if t.get("symbol") == symbol and t.get("status") == "CLOSED"][:10]

    if not sym_closed:
        return {
            "symbol": symbol,
            "recentClosed": 0,
            "winRate": None,
            "lossStreak": 0,
            "netPnlUsd": 0.0,
            "tiltWarning": False,
            "summary": f"No prior closed trades on {symbol} (clean slate)",
        }

    wins = sum(1 for t in sym_closed if float(t.get("pnl") or 0) > 0)
    net_pnl = sum(float(t.get("pnl") or 0) for t in sym_closed)
    loss_streak = 0
    for t in sym_closed:
        if float(t.get("pnl") or 0) < 0:
            loss_streak += 1
        else:
            break

    tilt = loss_streak >= 3
    return {
        "symbol": symbol,
        "recentClosed": len(sym_closed),
        "winRate": round(wins / len(sym_closed), 3),
        "lossStreak": loss_streak,
        "netPnlUsd": round(net_pnl, 2),
        "tiltWarning": tilt,
        "summary": f"{wins}/{len(sym_closed)} wins (net ${net_pnl:+.0f}, lossStreak={loss_streak}{' TILT' if tilt else ''})",
    }


async def _tool_search_breaking_news(args: dict, ctx: dict) -> dict:
    from services.trade.agents import sentiment_agent

    symbol = str(args.get("symbol") or ctx["symbol"])
    query = str(args.get("query") or "").strip() or None
    items = await sentiment_agent.fetch_news_items(symbol, limit=4, query=query)
    if not items:
        return {"symbol": symbol, "count": 0, "items": [], "summary": "No breaking headlines found"}

    bull = sum(1 for it in items if it.get("sentiment") == "BULLISH")
    bear = sum(1 for it in items if it.get("sentiment") == "BEARISH")
    compact = [
        {"title": it["title"][:90], "source": it["source"], "sentiment": it["sentiment"]}
        for it in items[:3]
    ]
    return {
        "symbol": symbol,
        "count": len(items),
        "bullish": bull,
        "bearish": bear,
        "topHeadlines": compact,
        "summary": f"{len(items)} headlines ({bull} bull / {bear} bear): {compact[0]['title'][:60]}",
    }


_DISPATCH = {
    "check_higher_timeframe": _tool_check_higher_timeframe,
    "get_orderbook_liquidity": _tool_get_orderbook_liquidity,
    "check_fee_adjusted_edge": _tool_check_fee_adjusted_edge,
    "inspect_recent_trade_memory": _tool_inspect_recent_trade_memory,
    "search_breaking_news": _tool_search_breaking_news,
}


async def execute_tool(name: str, args: dict, ctx: dict, caller: str = "agent") -> tuple[dict, dict]:
    """Execute a registered agent tool safely and return (result_dict, trace_entry)."""
    fn = _DISPATCH.get(name)
    t0 = time.perf_counter()
    clean_args = dict(args or {})
    if fn is None:
        res = {"error": f"Unknown tool: {name}", "summary": f"unknown tool {name}"}
        ok = False
    else:
        try:
            res = await fn(clean_args, ctx)
            ok = "error" not in res
            # Share live spread across subsequent tools in the same cycle
            if name == "get_orderbook_liquidity" and "spreadBps" in res:
                ctx["last_spread_bps"] = float(res["spreadBps"])
        except Exception as e:
            log.warning(f"[tool:{name}] failed: {e}")
            res = {"error": str(e), "summary": f"error: {str(e)[:60]}"}
            ok = False

    dur_ms = int((time.perf_counter() - t0) * 1000)
    trace_entry = {
        "tool": name,
        "args": clean_args,
        "caller": caller,
        "ok": ok,
        "durationMs": dur_ms,
        "summary": str(res.get("summary") or str(res)[:100]),
    }
    return res, trace_entry
