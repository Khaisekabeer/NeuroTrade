"""Orchestrator Agent — LLM meta-reasoner that weighs all specialist signals.

Supported providers (set LLM_PROVIDER in .env):
  - 'ollama'   — local Llama 3 or any Ollama model (FREE, offline, default)
                 Receives the full scraped news context from the Sentiment Agent.
  - 'deepseek' — DeepSeek Chat API (FREE $0.50 credit)
  - 'openai'   — OpenAI Chat Completions (paid, most reliable)
  - 'none'     — pure weighted vote, no LLM calls

The deterministic weighted-vote fallback always runs if LLM fails, ensuring
the trading engine never stalls due to an external API outage.
"""
from __future__ import annotations
import json
import logging
from typing import Optional
import aiohttp
from config import cfg

log = logging.getLogger("orchestrator_agent")


# ── Deterministic fallback ────────────────────────────────────────────────────

def deterministic_vote(agents: dict) -> dict:
    """
    Weighted vote across all specialist agents.
    Used when LLM is disabled or unavailable.
    Thresholds: LONG if score > 0.18, SHORT if score < -0.18, else FLAT.
    """
    w = cfg.weights
    vote, wsum = 0.0, 0.0
    for name, a in agents.items():
        s = float(a.get("signal", 0) or 0)
        c = float(a.get("confidence", 0.5) or 0.5)
        weight = w.get(name, 0.2)
        vote  += s * c * weight
        wsum  += c * weight

    score = vote / wsum if wsum > 0 else 0.0
    avg_conf = wsum / sum(w.values()) if sum(w.values()) > 0 else 0.0
    signal = "LONG" if score > 0.25 else "SHORT" if score < -0.25 else "FLAT"
    
    # Confidence is scaled by how confident the agents were overall
    confidence = min(1.0, abs(score) * 2.5 * avg_conf)

    if confidence < 0.40:
        signal = "FLAT"

    return {
        "signal":     signal,
        "confidence": float(confidence),
        "rationale":  f"Weighted vote: score={score:.3f} (S={agents.get('sentiment',{}).get('signal',0):.2f} T={agents.get('technical',{}).get('signal',0):.2f} ML={agents.get('ml',{}).get('signal',0):.2f})",
    }


# ── LLM Providers ─────────────────────────────────────────────────────────────

async def _call_ollama(messages: list) -> str:
    """Call local Ollama (llama3 or any model via ollama serve)."""
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{cfg.ollama_url}/api/chat",
            json={
                "model":    cfg.ollama_model,
                "messages": messages,
                "stream":   False,
                "options":  {"temperature": 0.1},
            },
            timeout=aiohttp.ClientTimeout(total=45),  # local LLM may be slower
        ) as resp:
            if resp.status != 200:
                raise Exception(f"Ollama error {resp.status}: {await resp.text()}")
            data = await resp.json()
            return data.get("message", {}).get("content", "")


async def _call_deepseek(messages: list) -> str:
    """Call DeepSeek's OpenAI-compatible API."""
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://api.deepseek.com/chat/completions",
            headers={
                "Authorization": f"Bearer {cfg.deepseek_api_key}",
                "Content-Type":  "application/json",
            },
            json={
                "model":       cfg.deepseek_model,
                "messages":    messages,
                "temperature": 0.1,
                "max_tokens":  200,
                "stream":      False,
            },
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            if resp.status != 200:
                raise Exception(f"DeepSeek error {resp.status}: {await resp.text()}")
            data = await resp.json()
            return data["choices"][0]["message"]["content"]


async def _call_openai(messages: list) -> str:
    """Call OpenAI Chat Completions API."""
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {cfg.openai_api_key}",
                "Content-Type":  "application/json",
            },
            json={
                "model":       cfg.llm_model,
                "messages":    messages,
                "temperature": 0.1,
                "max_tokens":  200,
            },
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            if resp.status != 200:
                raise Exception(f"OpenAI error {resp.status}: {await resp.text()}")
            data = await resp.json()
            return data["choices"][0]["message"]["content"]


# ── Main decision function ────────────────────────────────────────────────────

async def decide(
    symbol: str,
    agents: dict,
    portfolio: dict,
    position: Optional[dict],
) -> dict:
    """
    Make the final trading decision for a symbol.

    Returns {signal: "LONG"|"SHORT"|"FLAT", confidence: float, rationale: str}.
    Falls back to weighted vote if LLM is unavailable or disabled.
    """
    # Short-circuit: no LLM configured
    if cfg.llm_provider == "none" or not cfg.llm_provider:
        return deterministic_vote(agents)

    # Gather the latest scraped news headlines for this symbol
    # so the local LLM has the freshest context, not just indicator numbers
    news_context = ""
    try:
        from agents import sentiment_agent as _sa
        cached = _sa._cache.get(symbol.split("/")[0].upper(), {})
        headlines = cached.get("headlines", [])
        if headlines:
            news_context = (
                f"\n\nLatest {len(headlines[:8])} news headlines for {symbol}:\n"
                + "\n".join(f"  - {h}" for h in headlines[:8])
            )
    except Exception:
        pass

    # Build LLM prompt with full context
    agent_summary = "\n".join(
        f"  {name}: signal={a.get('signal')} conf={a.get('confidence', 0):.2f} | {a.get('rationale', '')}"
        for name, a in agents.items()
    )
    pos_str = f"{position['side']} size={position['size']:.4f}" if position else "none"
    user_prompt = (
        f"Symbol: {symbol}\n"
        f"Current position: {pos_str}\n"
        f"Equity: ${portfolio['equity']:,.2f} | "
        f"Exposure: {portfolio['exposure']*100:.1f}% | "
        f"Drawdown: {portfolio['drawdown']*100:.1f}%\n\n"
        f"Specialist agent signals:\n{agent_summary}"
        f"{news_context}\n\n"
        "Make the final trading decision. "
        "Respond ONLY with valid JSON (no markdown, no extra text):\n"
        '{"signal": "LONG|SHORT|FLAT", "confidence": 0.0-1.0, "rationale": "<one sentence>"}'
    )
    system_prompt = (
        "You are the orchestrator of a production multi-agent crypto trading system. "
        "You receive quantitative signals from specialist agents (sentiment, technical, ML, risk) "
        "AND the latest crypto news headlines. "
        "Your job: make the final, risk-adjusted trading decision. "
        "Be conservative — prefer FLAT when signals conflict or news is ambiguous. "
        "Output ONLY the JSON object — no markdown, no extra text."
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user",   "content": user_prompt},
    ]

    try:
        if cfg.llm_provider == "ollama":
            text = await _call_ollama(messages)
        elif cfg.llm_provider == "deepseek" and cfg.deepseek_api_key:
            text = await _call_deepseek(messages)
        elif cfg.llm_provider == "openai" and cfg.openai_api_key:
            text = await _call_openai(messages)
        else:
            log.debug(f"[orchestrator] No keys for provider '{cfg.llm_provider}', using vote")
            return deterministic_vote(agents)

        # Parse LLM response
        raw = text[text.find("{") : text.rfind("}") + 1]
        obj = json.loads(raw)
        sig = str(obj.get("signal", "FLAT")).upper()
        if sig not in ("LONG", "SHORT", "FLAT"):
            sig = "FLAT"
        return {
            "signal":     sig,
            "confidence": float(max(0.0, min(1.0, obj.get("confidence", 0.5)))),
            "rationale":  str(obj.get("rationale", "LLM decision")),
        }

    except Exception as e:
        log.warning(f"[orchestrator] LLM failed for {symbol}: {e} — using weighted vote")
        return deterministic_vote(agents)
