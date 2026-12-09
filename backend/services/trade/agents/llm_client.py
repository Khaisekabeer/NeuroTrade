"""Unified async LLM client with Ollama & Gemini Tool Calling, Auto-Model Resolution & Telemetry.

Cost modes (cfg.llm_cost_mode — also switchable live via POST /api/llm/config):
  - 'eco'        (DEFAULT) — $0 local sentiment + LLM tool-calling on real trade candidates / open position reviews
  - 'local_only' ($0)      — never calls cloud APIs (Gemini/OpenAI/DeepSeek); uses local Ollama (if running) + local quant
  - 'full'                 — calls LLM on changed headlines + orchestrator

Failover chain (both chat_json and chat_with_tools):
  1. Primary provider configured via LLM_PROVIDER ('ollama' | 'gemini' | 'deepseek' | 'openai')
  2. Automatic Gemini fallback whenever GEMINI_API_KEY is configured and primary fails (unless 'local_only')
  3. Automatic Ollama fallback when primary is a cloud provider that fails and Ollama is running locally
  4. Returns (None, reason) so callers degrade cleanly to local lexicon / deterministic tool chain at $0 cost
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import time
from typing import Any, Optional

import aiohttp

from shared.config import cfg

log = logging.getLogger("llm_client")

# Reference blended pricing per 1M tokens for Gemini Flash-Lite (for UI estimate only)
_EST_INPUT_USD_PER_M = 0.075
_EST_OUTPUT_USD_PER_M = 0.30

_GEMINI_FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
]
_resolved_gemini_model: Optional[str] = None
_resolved_ollama_model: Optional[str] = None
_ollama_model_checked_at: float = 0.0
_ollama_backoff_until: float = 0.0

_usage: dict = {
    "day": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    "cloudCalls": 0,
    "ollamaCalls": 0,
    "savedCalls": 0,
    "savedBreakdown": {},
    "promptTokens": 0,
    "outputTokens": 0,
    "totalTokens": 0,
    "lastProvider": "none",
    "lastCallTs": 0,
}


def _rollover_day_if_needed() -> None:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if _usage["day"] != today:
        _usage.update(
            {
                "day": today,
                "cloudCalls": 0,
                "ollamaCalls": 0,
                "savedCalls": 0,
                "savedBreakdown": {},
                "promptTokens": 0,
                "outputTokens": 0,
                "totalTokens": 0,
            }
        )


def record_saved(reason: str) -> None:
    """Track every cloud LLM call avoided by caching, Eco gating, local_only mode, or budget guard."""
    _rollover_day_if_needed()
    _usage["savedCalls"] += 1
    bd = _usage["savedBreakdown"]
    bd[reason] = bd.get(reason, 0) + 1


def _record_tokens(provider: str, prompt_tok: int, output_tok: int) -> None:
    _rollover_day_if_needed()
    if provider == "ollama":
        _usage["ollamaCalls"] += 1
    else:
        _usage["cloudCalls"] += 1
        _usage["promptTokens"] += max(0, int(prompt_tok))
        _usage["outputTokens"] += max(0, int(output_tok))
        _usage["totalTokens"] = _usage["promptTokens"] + _usage["outputTokens"]
    _usage["lastProvider"] = provider
    _usage["lastCallTs"] = int(time.time() * 1000)


def _estimate_tokens(messages: list[dict], response_text: str) -> tuple[int, int]:
    in_chars = sum(len(str(m.get("content", ""))) for m in messages)
    return max(1, in_chars // 4), max(1, len(response_text) // 4)


def is_cloud_budget_exhausted() -> bool:
    """Return True only when a positive (>0) daily budget threshold is configured and reached."""
    _rollover_day_if_needed()
    if cfg.llm_daily_call_budget > 0 and _usage["cloudCalls"] >= cfg.llm_daily_call_budget:
        return True
    if cfg.llm_daily_token_budget > 0 and _usage["totalTokens"] >= cfg.llm_daily_token_budget:
        return True
    return False


def get_llm_stats() -> dict:
    """Return live token usage, estimated spend, saved calls, active models, and cost guard config."""
    _rollover_day_if_needed()
    est_cost = (
        (_usage["promptTokens"] / 1_000_000.0) * _EST_INPUT_USD_PER_M
        + (_usage["outputTokens"] / 1_000_000.0) * _EST_OUTPUT_USD_PER_M
    )
    total_considered = _usage["cloudCalls"] + _usage["savedCalls"]
    savings_pct = (
        round((_usage["savedCalls"] / total_considered) * 100.0, 1)
        if total_considered > 0
        else 100.0 if cfg.llm_cost_mode == "local_only" else 0.0
    )
    return {
        "day": _usage["day"],
        "costMode": cfg.llm_cost_mode,
        "dailyCallBudget": cfg.llm_daily_call_budget,
        "dailyTokenBudget": cfg.llm_daily_token_budget,
        "unlimited": cfg.llm_daily_call_budget <= 0 and cfg.llm_daily_token_budget <= 0,
        "minIntervalSeconds": cfg.llm_min_interval_seconds,
        "sentimentCacheTtl": cfg.sentiment_cache_ttl,
        "cloudCallsToday": _usage["cloudCalls"],
        "ollamaCallsToday": _usage["ollamaCalls"],
        "savedCallsToday": _usage["savedCalls"],
        "savingsPct": savings_pct,
        "savedBreakdown": dict(_usage["savedBreakdown"]),
        "promptTokensToday": _usage["promptTokens"],
        "outputTokensToday": _usage["outputTokens"],
        "totalTokensToday": _usage["totalTokens"],
        "estCostUsdToday": round(est_cost, 6),
        "budgetExhausted": is_cloud_budget_exhausted(),
        "activeGeminiModel": _resolved_gemini_model or cfg.gemini_model,
        "activeOllamaModel": _resolved_ollama_model or cfg.ollama_model,
        "lastProvider": _usage["lastProvider"],
        "lastCallTs": _usage["lastCallTs"],
        "searxngConfigured": bool(cfg.searxng_url),
        "searxngUrl": cfg.searxng_url,
    }


def reset_daily_usage() -> None:
    _usage.update(
        {
            "day": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "cloudCalls": 0,
            "ollamaCalls": 0,
            "savedCalls": 0,
            "savedBreakdown": {},
            "promptTokens": 0,
            "outputTokens": 0,
            "totalTokens": 0,
        }
    )


# ── Ollama Dynamic Model Resolution & Tool Schema Conversion ──────────────────

async def _resolve_ollama_model(session: aiohttp.ClientSession, timeout_s: int = 5) -> str:
    """Resolve the best installed Ollama model via /api/tags (prevents 404 when tag/version differs)."""
    global _resolved_ollama_model, _ollama_model_checked_at

    if _resolved_ollama_model and (time.time() - _ollama_model_checked_at) < 300.0:
        return _resolved_ollama_model

    configured = (cfg.ollama_model or "llama3.2").strip()
    try:
        async with session.get(
            f"{cfg.ollama_url}/api/tags",
            timeout=aiohttp.ClientTimeout(total=timeout_s),
        ) as resp:
            if resp.status != 200:
                return configured
            data = await resp.json()
            installed = [str(m.get("name") or "") for m in (data.get("models") or []) if m.get("name")]
            if not installed:
                raise RuntimeError("Ollama is running but no local models are installed (run: ollama pull llama3.2)")

            cfg_low = configured.lower()
            cfg_base = cfg_low.split(":")[0]

            chosen = (
                next((m for m in installed if m.lower() == cfg_low), None)
                or next((m for m in installed if m.lower() == f"{cfg_base}:latest"), None)
                or next((m for m in installed if m.lower().startswith(f"{cfg_base}:")), None)
                or next((m for m in installed if m.lower().startswith(cfg_base)), None)
                or installed[0]
            )
            if chosen != _resolved_ollama_model:
                log.info(f"[llm_client] Resolved active Ollama model: {chosen} (configured: {configured})")
            _resolved_ollama_model = chosen
            _ollama_model_checked_at = time.time()
            return chosen
    except Exception:
        if _resolved_ollama_model:
            return _resolved_ollama_model
        raise


def _normalize_json_schema_types(obj: Any) -> Any:
    """Convert Gemini uppercase OpenAPI types ('OBJECT', 'STRING', ...) to standard JSON Schema lowercase."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "type" and isinstance(v, str):
                out[k] = v.lower()
            else:
                out[k] = _normalize_json_schema_types(v)
        return out
    if isinstance(obj, list):
        return [_normalize_json_schema_types(x) for x in obj]
    return obj


def _to_ollama_tools(tool_declarations: list[dict]) -> list[dict]:
    """Convert internal tool declarations into Ollama / OpenAI-compatible function tool specs."""
    tools = []
    for td in tool_declarations or []:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": td["name"],
                    "description": td.get("description", ""),
                    "parameters": _normalize_json_schema_types(td.get("parameters", {"type": "object", "properties": {}})),
                },
            }
        )
    return tools


async def _call_ollama(messages: list[dict], timeout_s: int = 15) -> tuple[str, int, int]:
    async with aiohttp.ClientSession() as session:
        model_name = await _resolve_ollama_model(session, timeout_s=min(5, timeout_s))
        async with session.post(
            f"{cfg.ollama_url}/api/chat",
            json={
                "model": model_name,
                "messages": messages,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.1, "num_predict": 200},
            },
            timeout=aiohttp.ClientTimeout(total=timeout_s),
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Ollama error {resp.status}: {(await resp.text())[:240]}")
            data = await resp.json()
            text = data.get("message", {}).get("content", "")
            return text, int(data.get("prompt_eval_count", 0)), int(data.get("eval_count", 0))


async def _call_gemini(
    messages: list[dict], timeout_s: int = 15, max_output_tokens: int = 180
) -> tuple[str, int, int]:
    """Call Google Gemini REST API using x-goog-api-key header + JSON output mode."""
    global _resolved_gemini_model

    system_parts = [m["content"] for m in messages if m.get("role") == "system"]
    contents = [
        {
            "role": "model" if m.get("role") == "assistant" else "user",
            "parts": [{"text": m["content"]}],
        }
        for m in messages
        if m.get("role") != "system"
    ]

    payload: dict = {
        "contents": contents,
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": max_output_tokens,
            "responseMimeType": "application/json",
        },
    }
    if system_parts:
        payload["system_instruction"] = {"parts": [{"text": "\n".join(system_parts)}]}

    models_to_try: list[str] = []
    for m in [_resolved_gemini_model, cfg.gemini_model, *_GEMINI_FALLBACK_MODELS]:
        if m and m not in models_to_try:
            models_to_try.append(m)

    last_err = "No Gemini models available"
    async with aiohttp.ClientSession() as session:
        for model_name in models_to_try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
            async with session.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": cfg.gemini_api_key,
                },
                json=payload,
                timeout=aiohttp.ClientTimeout(total=timeout_s),
            ) as resp:
                if resp.status == 404:
                    last_err = f"Gemini 404 for {model_name}: {(await resp.text())[:180]}"
                    continue
                if resp.status != 200:
                    raise RuntimeError(f"Gemini error {resp.status} ({model_name}): {(await resp.text())[:240]}")
                data = await resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    raise RuntimeError(f"Gemini ({model_name}) returned empty candidates")
                parts = candidates[0].get("content", {}).get("parts") or []
                text = "".join(p.get("text", "") for p in parts)

                meta = data.get("usageMetadata") or {}
                p_tok = int(meta.get("promptTokenCount") or 0)
                o_tok = int(meta.get("candidatesTokenCount") or 0)
                if p_tok == 0 and o_tok == 0:
                    p_tok, o_tok = _estimate_tokens(messages, text)

                if _resolved_gemini_model != model_name:
                    _resolved_gemini_model = model_name
                    log.info(f"[llm_client] Resolved active Gemini model: {model_name}")
                return text, p_tok, o_tok

    raise RuntimeError(last_err)


async def _call_deepseek(
    messages: list[dict], timeout_s: int = 15, max_output_tokens: int = 180
) -> tuple[str, int, int]:
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://api.deepseek.com/chat/completions",
            headers={
                "Authorization": f"Bearer {cfg.deepseek_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": cfg.deepseek_model,
                "messages": messages,
                "temperature": 0.1,
                "max_tokens": max_output_tokens,
                "stream": False,
            },
            timeout=aiohttp.ClientTimeout(total=timeout_s),
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"DeepSeek error {resp.status}: {(await resp.text())[:240]}")
            data = await resp.json()
            text = data["choices"][0]["message"]["content"]
            u = data.get("usage") or {}
            p_tok, o_tok = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
            if p_tok == 0:
                p_tok, o_tok = _estimate_tokens(messages, text)
            return text, p_tok, o_tok


async def _call_openai(
    messages: list[dict], timeout_s: int = 15, max_output_tokens: int = 180
) -> tuple[str, int, int]:
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {cfg.openai_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": cfg.llm_model,
                "messages": messages,
                "temperature": 0.1,
                "max_tokens": max_output_tokens,
            },
            timeout=aiohttp.ClientTimeout(total=timeout_s),
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"OpenAI error {resp.status}: {(await resp.text())[:240]}")
            data = await resp.json()
            text = data["choices"][0]["message"]["content"]
            u = data.get("usage") or {}
            p_tok, o_tok = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
            if p_tok == 0:
                p_tok, o_tok = _estimate_tokens(messages, text)
            return text, p_tok, o_tok


async def chat_json(
    messages: list[dict],
    tag: str = "llm",
    ollama_timeout: int = 15,
    cloud_timeout: int = 15,
    max_output_tokens: int = 180,
) -> tuple[Optional[str], str]:
    """Call primary LLM provider with automatic Gemini/Ollama fallback."""
    global _ollama_backoff_until
    primary = (cfg.llm_provider or "none").lower().strip()
    mode = (cfg.llm_cost_mode or "eco").lower().strip()

    if primary == "none":
        return None, "none"

    if mode == "local_only":
        attempts = ["ollama"] if primary == "ollama" else []
        if not attempts:
            record_saved("local_only_mode")
            return None, "local_only"
    else:
        attempts = [primary]
        if cfg.gemini_api_key and primary != "gemini":
            attempts.append("gemini")

    for provider in attempts:
        is_cloud = provider != "ollama"
        if is_cloud and is_cloud_budget_exhausted():
            record_saved("daily_budget_guard")
            log.info(
                f"[{tag}] Cloud LLM daily budget reached "
                f"({_usage['cloudCalls']}/{cfg.llm_daily_call_budget} calls, "
                f"{_usage['totalTokens']}/{cfg.llm_daily_token_budget} tok) — using $0 fallback"
            )
            return None, "budget_cap"

        if provider == "ollama" and time.time() < _ollama_backoff_until:
            continue

        try:
            if provider == "ollama":
                text, p_tok, o_tok = await _call_ollama(messages, timeout_s=ollama_timeout)
                _ollama_backoff_until = 0.0
            elif provider == "gemini":
                if not cfg.gemini_api_key:
                    continue
                text, p_tok, o_tok = await _call_gemini(
                    messages, timeout_s=cloud_timeout, max_output_tokens=max_output_tokens
                )
            elif provider == "deepseek":
                if not cfg.deepseek_api_key:
                    continue
                text, p_tok, o_tok = await _call_deepseek(
                    messages, timeout_s=cloud_timeout, max_output_tokens=max_output_tokens
                )
            elif provider == "openai":
                if not cfg.openai_api_key:
                    continue
                text, p_tok, o_tok = await _call_openai(
                    messages, timeout_s=cloud_timeout, max_output_tokens=max_output_tokens
                )
            else:
                continue

            if text and text.strip():
                _record_tokens(provider, p_tok, o_tok)
                if provider != primary:
                    log.info(f"[{tag}] succeeded via {provider} ({p_tok}+{o_tok} tok)")
                return text, provider
        except Exception as e:
            if provider == "ollama":
                _ollama_backoff_until = time.time() + 30.0
            log.warning(f"[{tag}] {provider} call failed: {e}")

    return None, "none"


# ── Native Tool-Calling ReAct Loops (Ollama + Gemini) ────────────────────────

async def _chat_with_tools_ollama(
    system_prompt: str,
    user_prompt: str,
    tool_declarations: list[dict],
    tool_executor,
    max_steps: int = 3,
    tag: str = "agent",
    ollama_timeout: int = 25,
    max_output_tokens: int = 260,
) -> tuple[Optional[str], str, list[dict]]:
    """Native Ollama /api/chat tool-calling ReAct loop (with JSON prompt fallback for non-tool models)."""
    global _ollama_backoff_until

    if time.time() < _ollama_backoff_until:
        return None, "ollama_backoff", []

    ollama_tools = _to_ollama_tools(tool_declarations)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    tool_trace: list[dict] = []
    use_native_tools = bool(ollama_tools)

    async with aiohttp.ClientSession() as session:
        try:
            model_name = await _resolve_ollama_model(session, timeout_s=5)
        except Exception as e:
            _ollama_backoff_until = time.time() + 30.0
            log.warning(f"[{tag}] Ollama unavailable for tool calling: {e}")
            return None, "ollama_offline", []

        for step in range(max_steps + 1):
            allow_tools = step < max_steps and bool(ollama_tools)
            payload: dict[str, Any] = {
                "model": model_name,
                "messages": messages,
                "stream": False,
                "options": {"temperature": 0.1, "num_predict": max_output_tokens},
            }

            if allow_tools and use_native_tools:
                payload["tools"] = ollama_tools
            else:
                payload["format"] = "json"
                if allow_tools and not use_native_tools:
                    # JSON-guided tool-selection fallback for models without native `tools` support
                    tool_names = ", ".join(t["name"] for t in tool_declarations)
                    if step == 0:
                        messages[0]["content"] = (
                            system_prompt
                            + f"\nAvailable tools: [{tool_names}]. "
                            + 'To call a tool respond with JSON {"tool":"<name>","args":{...}}. '
                            + 'When ready for final decision respond with {"signal":"LONG|SHORT|FLAT","confidence":0.0-1.0,"rationale":"..."}.'
                        )

            try:
                async with session.post(
                    f"{cfg.ollama_url}/api/chat",
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=ollama_timeout),
                ) as resp:
                    if resp.status == 400 and use_native_tools:
                        err_body = (await resp.text())[:240]
                        if "does not support tools" in err_body.lower():
                            log.info(f"[{tag}] Ollama model {model_name} lacks native tools — switching to JSON tool-selection loop")
                            use_native_tools = False
                            continue
                        raise RuntimeError(f"Ollama 400 ({model_name}): {err_body}")
                    if resp.status != 200:
                        raise RuntimeError(f"Ollama {resp.status} ({model_name}): {(await resp.text())[:240]}")
                    data = await resp.json()
            except Exception as e:
                _ollama_backoff_until = time.time() + 30.0
                log.warning(f"[{tag}] Ollama tool step {step} failed: {e}")
                return None, "none", tool_trace

            _ollama_backoff_until = 0.0
            msg = data.get("message") or {}
            content = str(msg.get("content") or "").strip()
            tool_calls = msg.get("tool_calls") or []
            p_tok = int(data.get("prompt_eval_count") or 0)
            o_tok = int(data.get("eval_count") or 0)
            _record_tokens("ollama", p_tok, o_tok)

            # Case 1: Native Ollama tool_calls
            if tool_calls and allow_tools:
                messages.append(msg)
                for tc in tool_calls[:3]:
                    fn_obj = tc.get("function") or {}
                    fn_name = str(fn_obj.get("name") or "").strip()
                    raw_args = fn_obj.get("arguments") or {}
                    if isinstance(raw_args, str):
                        try:
                            fn_args = json.loads(raw_args)
                        except Exception:
                            fn_args = {}
                    elif isinstance(raw_args, dict):
                        fn_args = raw_args
                    else:
                        fn_args = {}

                    result_obj, trace_entry = await tool_executor(fn_name, fn_args, caller=f"ollama:{model_name}")
                    tool_trace.append(trace_entry)
                    messages.append(
                        {
                            "role": "tool",
                            "name": fn_name,
                            "content": json.dumps(result_obj, default=str),
                        }
                    )
                continue

            # Case 2: JSON-guided tool call fallback (when model returns {"tool": "...", "args": {...}})
            if content and allow_tools:
                try:
                    raw_json = content[content.find("{") : content.rfind("}") + 1] if "{" in content else ""
                    parsed = json.loads(raw_json) if raw_json else {}
                except Exception:
                    parsed = {}

                if isinstance(parsed, dict) and parsed.get("tool"):
                    fn_name = str(parsed["tool"]).strip()
                    fn_args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}
                    result_obj, trace_entry = await tool_executor(fn_name, fn_args, caller=f"ollama:{model_name}")
                    tool_trace.append(trace_entry)
                    messages.append({"role": "assistant", "content": content})
                    messages.append(
                        {
                            "role": "user",
                            "content": f"Tool observation ({fn_name}): {json.dumps(result_obj, default=str)}. Call another tool or return final decision JSON.",
                        }
                    )
                    continue

            # Case 3: Final JSON decision
            if content:
                if "{" in content and "}" in content:
                    return content, f"ollama:{model_name}", tool_trace
                # Ask once more strictly for JSON if the model returned prose
                if step < max_steps:
                    messages.append({"role": "assistant", "content": content})
                    messages.append(
                        {
                            "role": "user",
                            "content": 'Return ONLY valid JSON: {"signal":"LONG|SHORT|FLAT","confidence":0.0-1.0,"rationale":"<max 22 words>"}',
                        }
                    )
                    continue
                return content, f"ollama:{model_name}", tool_trace

            return None, "none", tool_trace

    return None, "none", tool_trace


async def _chat_with_tools_gemini(
    system_prompt: str,
    user_prompt: str,
    tool_declarations: list[dict],
    tool_executor,
    max_steps: int = 3,
    tag: str = "agent",
    cloud_timeout: int = 18,
    max_output_tokens: int = 240,
) -> tuple[Optional[str], str, list[dict]]:
    """Native Gemini Function-Calling ReAct loop (bounded max_steps, unlimited unless budget > 0)."""
    global _resolved_gemini_model

    if not cfg.gemini_api_key:
        return None, "no_gemini_key", []
    if is_cloud_budget_exhausted():
        record_saved("daily_budget_guard")
        return None, "budget_cap", []

    models_to_try: list[str] = []
    for m in [_resolved_gemini_model, cfg.gemini_model, *_GEMINI_FALLBACK_MODELS]:
        if m and m not in models_to_try:
            models_to_try.append(m)

    contents: list[dict] = [{"role": "user", "parts": [{"text": user_prompt}]}]
    tool_trace: list[dict] = []

    async with aiohttp.ClientSession() as session:
        for step in range(max_steps + 1):
            if is_cloud_budget_exhausted():
                record_saved("daily_budget_guard")
                return None, "budget_cap", tool_trace

            # On final step (step == max_steps), omit tools to force a final JSON decision
            use_tools = step < max_steps and bool(tool_declarations)
            payload: dict = {
                "contents": contents,
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "generationConfig": {
                    "temperature": 0.1,
                    "maxOutputTokens": max_output_tokens,
                },
            }
            if use_tools:
                payload["tools"] = [{"functionDeclarations": tool_declarations}]
                payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
            else:
                payload["generationConfig"]["responseMimeType"] = "application/json"

            data = None
            active_model = None
            last_err = "No Gemini models available"
            for model_name in models_to_try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
                try:
                    async with session.post(
                        url,
                        headers={
                            "Content-Type": "application/json",
                            "x-goog-api-key": cfg.gemini_api_key,
                        },
                        json=payload,
                        timeout=aiohttp.ClientTimeout(total=cloud_timeout),
                    ) as resp:
                        if resp.status == 404:
                            last_err = f"Gemini 404 ({model_name})"
                            continue
                        if resp.status != 200:
                            last_err = f"Gemini {resp.status} ({model_name}): {(await resp.text())[:200]}"
                            break
                        data = await resp.json()
                        active_model = model_name
                        if _resolved_gemini_model != model_name:
                            _resolved_gemini_model = model_name
                            log.info(f"[llm_client] Resolved active Gemini tool model: {model_name}")
                        break
                except Exception as e:
                    last_err = str(e)
                    break

            if not data or not active_model:
                log.warning(f"[{tag}] Gemini tool call failed at step {step}: {last_err}")
                return None, "none", tool_trace

            meta = data.get("usageMetadata") or {}
            p_tok = int(meta.get("promptTokenCount") or 0)
            o_tok = int(meta.get("candidatesTokenCount") or 0)
            candidates = data.get("candidates") or []
            if not candidates:
                return None, "none", tool_trace

            model_content = candidates[0].get("content") or {}
            parts = model_content.get("parts") or []
            text_chunks = [p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p]
            fn_calls = [p["functionCall"] for p in parts if isinstance(p, dict) and "functionCall" in p]

            if p_tok == 0 and o_tok == 0:
                p_tok, o_tok = _estimate_tokens([{"content": user_prompt}], "".join(text_chunks))
            _record_tokens("gemini", p_tok, o_tok)

            if fn_calls and use_tools:
                contents.append({"role": "model", "parts": parts})
                response_parts = []
                for fc in fn_calls[:3]:
                    fn_name = str(fc.get("name", ""))
                    fn_args = fc.get("args") or {}
                    result_obj, trace_entry = await tool_executor(fn_name, fn_args, caller="gemini")
                    tool_trace.append(trace_entry)
                    response_parts.append(
                        {
                            "functionResponse": {
                                "name": fn_name,
                                "response": {"result": result_obj},
                            }
                        }
                    )
                contents.append({"role": "user", "parts": response_parts})
                continue

            final_text = "".join(text_chunks).strip()
            if final_text:
                return final_text, "gemini", tool_trace
            return None, "none", tool_trace

    return None, "none", tool_trace


async def chat_with_tools(
    system_prompt: str,
    user_prompt: str,
    tool_declarations: list[dict],
    tool_executor,
    max_steps: int = 3,
    tag: str = "agent",
    cloud_timeout: int = 18,
    ollama_timeout: int = 25,
    max_output_tokens: int = 240,
) -> tuple[Optional[str], str, list[dict]]:
    """Multi-provider Function-Calling ReAct loop: supports Ollama local tools & Gemini cloud tools.

    Returns (final_text, provider_used, tool_trace_list).
    - In 'local_only' mode: runs Ollama local tool-calling if LLM_PROVIDER=='ollama' ($0 cloud cost).
    - In 'eco' / 'full' mode: tries primary provider first (Ollama -> Gemini fallback, or Gemini -> Ollama fallback).
    """
    mode = (cfg.llm_cost_mode or "eco").lower().strip()
    primary = (cfg.llm_provider or "none").lower().strip()
    if primary == "none":
        return None, "none", []

    if mode == "local_only":
        attempts = ["ollama"] if primary == "ollama" else []
        if not attempts:
            return None, "local_only", []
    else:
        attempts: list[str] = []
        if primary == "ollama":
            attempts.append("ollama")
            if cfg.gemini_api_key:
                attempts.append("gemini")
        elif primary == "gemini":
            if cfg.gemini_api_key:
                attempts.append("gemini")
            attempts.append("ollama")
        else:
            if cfg.gemini_api_key:
                attempts.append("gemini")
            attempts.append("ollama")

    last_reason = "none"
    last_trace: list[dict] = []
    for provider in attempts:
        if provider == "ollama":
            text, used, trace = await _chat_with_tools_ollama(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                tool_declarations=tool_declarations,
                tool_executor=tool_executor,
                max_steps=max_steps,
                tag=tag,
                ollama_timeout=ollama_timeout,
                max_output_tokens=max_output_tokens,
            )
            if text:
                return text, used, trace
            last_reason, last_trace = used, trace
        elif provider == "gemini":
            text, used, trace = await _chat_with_tools_gemini(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                tool_declarations=tool_declarations,
                tool_executor=tool_executor,
                max_steps=max_steps,
                tag=tag,
                cloud_timeout=cloud_timeout,
                max_output_tokens=max_output_tokens,
            )
            if text:
                return text, used, trace
            last_reason, last_trace = used, trace

    return None, last_reason, last_trace
