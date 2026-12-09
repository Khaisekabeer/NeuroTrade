"""Operational Alerting Service — Telegram Bot API + Optional Webhook (Discord/Slack).

Zero extra dependencies (uses existing `aiohttp`).
Never raises into the trading path — alerting is strictly fire-and-forget with
per-event-key rate limiting so transient failures can never block order execution
or spam your phone.
"""
from __future__ import annotations

import asyncio
import html
import logging
import time
from collections import deque
from typing import Optional

import aiohttp

from shared.config import cfg

log = logging.getLogger("alerts")

_LEVEL_EMOJI = {
    "INFO": "ℹ️",
    "TRADE": "📈",
    "PROFIT": "✅",
    "WARNING": "⚠️",
    "CRITICAL": "🚨",
}

# Rate-limit duplicate alert keys (key -> last sent epoch seconds)
_last_sent: dict[str, float] = {}
_history: deque[dict] = deque(maxlen=50)


def is_telegram_configured() -> bool:
    return bool((cfg.telegram_bot_token or "").strip() and (cfg.telegram_chat_id or "").strip())


def is_webhook_configured() -> bool:
    return bool((cfg.alert_webhook_url or "").strip())


def get_alert_status() -> dict:
    return {
        "telegramConfigured": is_telegram_configured(),
        "telegramChatId": cfg.telegram_chat_id if is_telegram_configured() else "",
        "webhookConfigured": is_webhook_configured(),
        "recentAlerts": list(_history)[:15],
    }


def format_telegram_html(title: str, body: str, level: str = "INFO") -> str:
    lvl = level.upper()
    icon = _LEVEL_EMOJI.get(lvl, "ℹ️")
    safe_title = html.escape(title)
    safe_body = html.escape(body)
    mode_tag = "PAPER" if cfg.paper else "LIVE"
    return f"{icon} <b>[NeuroTrade · {mode_tag}] {safe_title}</b>\n<pre>{safe_body}</pre>"


async def send_alert(
    title: str,
    body: str,
    level: str = "INFO",
    dedupe_key: Optional[str] = None,
    min_interval_s: float = 0.0,
) -> dict:
    """Send an operational alert to Telegram (and optional webhook), recording it in history."""
    now = time.time()
    if dedupe_key and min_interval_s > 0:
        prev = _last_sent.get(dedupe_key, 0.0)
        if (now - prev) < min_interval_s:
            return {"ok": True, "skipped": "rate_limited"}
        _last_sent[dedupe_key] = now

    record = {
        "ts": int(now * 1000),
        "level": level.upper(),
        "title": title,
        "body": body,
        "delivered": [],
        "errors": [],
    }

    # 1. Telegram Bot API
    if is_telegram_configured():
        url = f"https://api.telegram.org/bot{cfg.telegram_bot_token.strip()}/sendMessage"
        payload = {
            "chat_id": cfg.telegram_chat_id.strip(),
            "text": format_telegram_html(title, body, level),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    if resp.status == 200:
                        record["delivered"].append("telegram")
                    else:
                        err = f"Telegram HTTP {resp.status}: {(await resp.text())[:180]}"
                        record["errors"].append(err)
                        log.warning(err)
        except Exception as e:
            err = f"Telegram error: {e}"
            record["errors"].append(err)
            log.warning(err)

    # 2. Optional Discord / Slack / Generic JSON Webhook
    if is_webhook_configured():
        wurl = cfg.alert_webhook_url.strip()
        icon = _LEVEL_EMOJI.get(level.upper(), "ℹ️")
        text_line = f"{icon} **[NeuroTrade]** {title}\n```\n{body}\n```"
        payload = {"content": text_line, "text": text_line}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    wurl,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    if 200 <= resp.status < 300:
                        record["delivered"].append("webhook")
                    else:
                        err = f"Webhook HTTP {resp.status}"
                        record["errors"].append(err)
                        log.warning(err)
        except Exception as e:
            err = f"Webhook error: {e}"
            record["errors"].append(err)
            log.warning(err)

    _history.appendleft(record)
    return {
        "ok": len(record["errors"]) == 0,
        "delivered": record["delivered"],
        "errors": record["errors"],
        "configured": is_telegram_configured() or is_webhook_configured(),
    }


def fire_alert(
    title: str,
    body: str,
    level: str = "INFO",
    dedupe_key: Optional[str] = None,
    min_interval_s: float = 0.0,
) -> None:
    """Schedule an async alert safely without blocking the caller or crashing offline loops."""
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(
            send_alert(title, body, level=level, dedupe_key=dedupe_key, min_interval_s=min_interval_s)
        )
    except RuntimeError:
        # No active event loop (e.g. synchronous unit test) — still record locally
        _history.appendleft(
            {
                "ts": int(time.time() * 1000),
                "level": level.upper(),
                "title": title,
                "body": body,
                "delivered": [],
                "errors": [],
            }
        )
