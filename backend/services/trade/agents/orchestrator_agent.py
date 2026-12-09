"""Orchestrator Agent — Hybrid Eco Tool-Calling ReAct Agent ($0 Local & Native Gemini Tools).

Architecture:
  1. Fast calibrated Quant Proposal across directional specialists (Technical, ML, Sentiment).
     Risk acts as a gate & Kelly sizer — never dilutes directional signal scores.
  2. Eco Flat-Bar Gate: on quiet FLAT candles with no open position, exits in <1ms ($0, 0 tools).
  3. On actionable setups (LONG/SHORT candidate or open position review):
     - '$0 Local' mode: runs our Deterministic Agentic Tool Chain across real market & memory
       tools (higher-TF trend/ADX, Bitget orderbook spread/imbalance, fee-edge check, trade memory,
       and news search on volatility spikes) and adjusts/approves/vetoes the trade at $0 cost!
     - 'Eco' / 'Full' mode: gives Gemini native Function Calling access to all 5 tools
       (`max_steps = 3`), recording every real tool invocation & observation in `toolTrace`,
       and falls back cleanly to the Local Tool Chain if budget is hit or Gemini fails.
"""
from __future__ import annotations
import json
import logging
import time
from typing import Optional

from shared.config import cfg

log = logging.getLogger("orchestrator_agent")

# {symbol: {"fingerprint": tuple, "ts": float, "result": dict}}
_orch_cache: dict[str, dict] = {}


def deterministic_vote(agents: dict, prefix: str = "local-quant $0") -> dict:
    """Calibrated directional consensus across Technical, ML, and Sentiment ($0, <1ms)."""
    tech = agents.get("technical") or {}
    ml = agents.get("ml") or {}
    sent = agents.get("sentiment") or {}

    t_s, t_c = float(tech.get("signal", 0.0) or 0.0), float(tech.get("confidence", 0.0) or 0.0)
    m_s, m_c = float(ml.get("signal", 0.0) or 0.0), float(ml.get("confidence", 0.0) or 0.0)
    s_s, s_c = float(sent.get("signal", 0.0) or 0.0), float(sent.get("confidence", 0.0) or 0.0)

    if cfg.timeframe in ("1m", "5m"):
        base_w = {"technical": 0.48, "ml": 0.34, "sentiment": 0.18}
    else:
        base_w = {"technical": 0.35, "ml": 0.40, "sentiment": 0.25}

    specialists = [
        ("technical", t_s, t_c, base_w["technical"]),
        ("ml", m_s, m_c, base_w["ml"]),
        ("sentiment", s_s, s_c, base_w["sentiment"]),
    ]

    num = 0.0
    den = 0.0
    active_dirs: list[tuple[str, float, float]] = []
    for name, s, c, w in specialists:
        eff_c = c if abs(s) >= 0.08 and c >= 0.12 else 0.0
        if eff_c > 0.0:
            num += s * eff_c * w
            den += eff_c * w
            active_dirs.append((name, s, eff_c))

    if den <= 1e-9:
        return {
            "signal": "FLAT",
            "confidence": 0.15,
            "rationale": f"[{prefix}] No active directional edge (T={t_s:+.2f} ML={m_s:+.2f} S={s_s:+.2f})",
            "toolTrace": [],
        }

    net_score = num / den
    lead_sign = 1.0 if net_score >= 0 else -1.0
    strong_opposing = [
        (name, s, c)
        for name, s, c in active_dirs
        if (s * lead_sign < 0) and abs(s) >= 0.20 and c >= 0.25
    ]
    conflict_mult = 0.65 if strong_opposing else 1.0
    adj_score = net_score * conflict_mult

    aligned_confs = [c for _, s, c in active_dirs if s * lead_sign > 0]
    lead_conf = max(aligned_confs) if aligned_confs else 0.0
    confidence = min(0.95, abs(adj_score) * 0.75 + lead_conf * 0.40) * conflict_mult

    entry_thresh = 0.22 if cfg.timeframe in ("1m", "5m") else 0.25
    signal = "LONG" if adj_score > entry_thresh else "SHORT" if adj_score < -entry_thresh else "FLAT"

    if confidence < cfg.min_confidence:
        signal = "FLAT"

    conflict_note = f" [conflict:{strong_opposing[0][0]}]" if strong_opposing else ""
    return {
        "signal": signal,
        "confidence": float(round(confidence, 3)),
        "rationale": (
            f"[{prefix}] score={adj_score:+.3f} conf={confidence:.0%}{conflict_note} "
            f"(T={t_s:+.2f}@{t_c:.0%} ML={m_s:+.2f}@{m_c:.0%} S={s_s:+.2f}@{s_c:.0%})"
        ),
        "toolTrace": [],
    }


def _signal_fingerprint(agents: dict, position: Optional[dict], det_signal: str) -> tuple:
    pos_side = position["side"] if position else "NONE"
    return (
        pos_side,
        det_signal,
        round(float(agents.get("ml", {}).get("signal", 0) or 0), 1),
        round(float(agents.get("technical", {}).get("signal", 0) or 0), 1),
        round(float(agents.get("sentiment", {}).get("signal", 0) or 0), 1),
    )


async def _run_local_tool_chain(
    symbol: str, det: dict, tool_ctx: Optional[dict]
) -> dict:
    """Execute the deterministic Agentic Tool Chain ($0) to verify setups before trading."""
    if not tool_ctx or det["signal"] == "FLAT":
        return det

    from services.trade.agents.tools import execute_tool, higher_timeframe_for

    sig = det["signal"]
    conf = float(det["confidence"])
    trace: list[dict] = []
    notes: list[str] = []

    # Tool 1: Higher-timeframe alignment & ADX regime
    htf = higher_timeframe_for(cfg.timeframe)
    htf_res, t1 = await execute_tool(
        "check_higher_timeframe", {"symbol": symbol, "timeframe": htf}, tool_ctx, caller="local-agent"
    )
    trace.append(t1)

    # Tool 2: Live Bitget order-book liquidity & spread
    ob_res, t2 = await execute_tool(
        "get_orderbook_liquidity", {"symbol": symbol}, tool_ctx, caller="local-agent"
    )
    trace.append(t2)

    # Tool 3: Fee-adjusted reward-to-cost check (uses live spread from Tool 2)
    fee_res, t3 = await execute_tool(
        "check_fee_adjusted_edge", {"symbol": symbol, "side": sig}, tool_ctx, caller="local-agent"
    )
    trace.append(t3)

    # Tool 4: Recent trade memory (anti-tilt / chop protection)
    mem_res, t4 = await execute_tool(
        "inspect_recent_trade_memory", {"symbol": symbol}, tool_ctx, caller="local-agent"
    )
    trace.append(t4)

    # Tool 5: Breaking news check if volatility is elevated (>0.35% per bar)
    if float(tool_ctx.get("atr_pct", 0.0)) >= 0.0035:
        _, t5 = await execute_tool(
            "search_breaking_news", {"symbol": symbol}, tool_ctx, caller="local-agent"
        )
        trace.append(t5)

    # Synthesize real tool observations into calibrated risk adjustments
    spread_bps = float(ob_res.get("spreadBps", 2.0))
    if spread_bps > 25.0:
        return {
            "signal": "FLAT",
            "confidence": 0.20,
            "rationale": f"[tool-veto $0] Spread too wide ({spread_bps:.1f}bps) — skipped {sig}",
            "toolTrace": trace,
        }

    if fee_res.get("netPositiveEdge") is False:
        return {
            "signal": "FLAT",
            "confidence": 0.25,
            "rationale": f"[tool-veto $0] TP/cost ratio too low ({fee_res.get('rewardToCostRatio')}x) — skipped {sig}",
            "toolTrace": trace,
        }

    htf_dir = htf_res.get("direction", "FLAT")
    htf_adx = float(htf_res.get("adx", 20.0))
    if htf_dir == sig:
        conf = min(0.95, conf + 0.07)
        notes.append(f"{htf} aligned")
    elif htf_dir != "FLAT" and htf_dir != sig and htf_adx >= 26.0 and abs(float(htf_res.get("signal", 0))) >= 0.45:
        conf = max(0.15, conf - 0.16)
        notes.append(f"{htf} opposed (ADX {htf_adx:.0f})")

    if mem_res.get("tiltWarning"):
        conf = max(0.15, conf - 0.15)
        notes.append(f"lossStreak={mem_res.get('lossStreak')}")

    if conf < cfg.min_confidence:
        return {
            "signal": "FLAT",
            "confidence": float(round(conf, 3)),
            "rationale": f"[tool-guard $0] {sig} downgraded to FLAT ({', '.join(notes) or 'low post-tool conf'})",
            "toolTrace": trace,
        }

    note_str = f" · {', '.join(notes)}" if notes else ""
    return {
        "signal": sig,
        "confidence": float(round(conf, 3)),
        "rationale": f"[agent-tools $0] {sig} verified ({len(trace)} tools{note_str}) | {det['rationale']}",
        "toolTrace": trace,
    }


async def decide(
    symbol: str,
    agents: dict,
    portfolio: dict,
    position: Optional[dict],
    tool_ctx: Optional[dict] = None,
) -> dict:
    """Make the final risk-adjusted trading decision with Hybrid Eco Tool Calling."""
    from services.trade.agents.llm_client import chat_with_tools, record_saved
    from services.trade.agents.tools import TOOL_DECLARATIONS, execute_tool, higher_timeframe_for

    mode = (cfg.llm_cost_mode or "eco").lower().strip()
    det = deterministic_vote(agents, prefix="local-quant $0")

    # 1. Flat-bar Eco Gate: zero tokens & zero extra tool latency on boring flat candles
    if position is None and det["signal"] == "FLAT" and mode in ("eco", "local_only"):
        record_saved("eco_flat_gate")
        det["rationale"] = det["rationale"].replace("[local-quant $0]", "[eco-gate $0]")
        return det

    # 2. Zero-cloud mode: if LLM_PROVIDER=ollama, run $0 local Ollama tool-calling;
    #    otherwise run our deterministic local ReAct Tool Chain ($0 cloud cost!)
    if cfg.llm_provider == "none" or not cfg.llm_provider or (mode == "local_only" and cfg.llm_provider != "ollama"):
        record_saved("local_only_tool_agent")
        return await _run_local_tool_chain(symbol, det, tool_ctx)

    fp = _signal_fingerprint(agents, position, det["signal"])

    # 3. Eco fingerprint + cooldown cache: avoid calling Gemini repeatedly on identical signals
    if mode == "eco":
        cached = _orch_cache.get(symbol)
        if cached:
            age = time.time() - cached["ts"]
            if cached["fingerprint"] == fp and age < max(cfg.llm_min_interval_seconds, 180):
                record_saved("eco_fingerprint_cache")
                res = dict(cached["result"])
                if "[cached]" not in res["rationale"]:
                    res["rationale"] = f"{res['rationale']} [cached]"
                return res

    # 4. Native Function-Calling ReAct Loop (Ollama local tools -> Gemini fallback, max_steps = 3)
    agent_lines = []
    for name in ("technical", "ml", "sentiment", "risk"):
        a = agents.get(name) or {}
        rat = str(a.get("rationale", ""))[:105]
        agent_lines.append(
            f"{name}: sig={float(a.get('signal', 0) or 0):+.2f} conf={float(a.get('confidence', 0) or 0):.2f} | {rat}"
        )
    pos_str = f"{position['side']} sz={position['size']:.4f}" if position else "FLAT"
    htf = higher_timeframe_for(cfg.timeframe)

    system_prompt = (
        f"You are an autonomous tool-using {cfg.timeframe} crypto trading agent. "
        "Before approving a LONG or SHORT trade, call 1-3 relevant tools to verify the setup "
        f"(especially check_higher_timeframe with timeframe='{htf}', get_orderbook_liquidity, "
        "check_fee_adjusted_edge, or inspect_recent_trade_memory). "
        "If already holding a position, output FLAT to keep holding under its SL/trailing-stop/TP bracket, "
        "and ONLY output the opposite direction with high confidence (>=0.65) on a decisive trend reversal. "
        "Approve the Quant Proposal when Risk is allowed, liquidity/fees pass, and no high-conviction opposition (>=25% conf) exists. "
        "Do NOT veto solely because news is neutral or 1m ML is near 50% noise (<15% conf). "
        'When ready, respond ONLY with JSON: {"signal":"LONG|SHORT|FLAT","confidence":0.0-1.0,"rationale":"<max 22 words>"}'
    )
    user_prompt = (
        f"{symbol} tf={cfg.timeframe} pos={pos_str} "
        f"exp={portfolio['exposure']*100:.0f}% dd={portfolio['drawdown']*100:.1f}%\n"
        f"Quant Proposal: {det['signal']} (conf={det['confidence']:.2f})\n"
        + "\n".join(agent_lines)
    )

    async def _exec(name: str, args: dict, caller: str = "gemini"):
        return await execute_tool(name, args, tool_ctx or {"symbol": symbol}, caller=caller)

    text, provider, tool_trace = await chat_with_tools(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        tool_declarations=TOOL_DECLARATIONS if tool_ctx else [],
        tool_executor=_exec,
        max_steps=3,
        tag=f"agent:{symbol}",
        max_output_tokens=220,
    )

    # Fallback cleanly to Local Tool Chain if Gemini unavailable or daily budget reached
    if not text:
        return await _run_local_tool_chain(symbol, det, tool_ctx)

    try:
        raw = text[text.find("{") : text.rfind("}") + 1]
        obj = json.loads(raw)
        sig = str(obj.get("signal", "FLAT")).upper()
        if sig not in ("LONG", "SHORT", "FLAT"):
            sig = "FLAT"
        conf = float(max(0.0, min(1.0, obj.get("confidence", det["confidence"]))))

        # Safety net: if Gemini approved a trade without calling liquidity/fee checks, run them locally
        if sig != "FLAT" and tool_ctx and not any(t["tool"] == "check_fee_adjusted_edge" for t in tool_trace):
            _, t_ob = await execute_tool("get_orderbook_liquidity", {"symbol": symbol}, tool_ctx, caller="safety-guard")
            fee_res, t_fee = await execute_tool("check_fee_adjusted_edge", {"symbol": symbol, "side": sig}, tool_ctx, caller="safety-guard")
            tool_trace.extend([t_ob, t_fee])
            if fee_res.get("netPositiveEdge") is False:
                sig = "FLAT"
                obj["rationale"] = f"Vetoed by fee-edge guard ({fee_res.get('rewardToCostRatio')}x)"

        tools_tag = f" · {len(tool_trace)} tools" if tool_trace else ""
        res = {
            "signal": sig,
            "confidence": conf,
            "rationale": f"[{provider}{tools_tag}] {obj.get('rationale', 'Tool-assisted decision')}",
            "toolTrace": tool_trace,
        }
        _orch_cache[symbol] = {"fingerprint": fp, "ts": time.time(), "result": res}
        return res
    except Exception as e:
        log.warning(f"[orchestrator] {provider} JSON parse failed for {symbol}: {e} — using local tool chain")
        return await _run_local_tool_chain(symbol, det, tool_ctx)
