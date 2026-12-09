"""Sentiment Agent — multi-source open-source crypto news aggregator + zero-token / gated sentiment scoring.

Free open-source / no-API-key news sources scraped concurrently:
  1. CoinDesk RSS          — https://www.coindesk.com/arc/outboundfeeds/rss/
  2. CoinTelegraph RSS     — https://cointelegraph.com/rss
  3. Decrypt RSS           — https://decrypt.co/feed
  4. CryptoNews RSS        — https://cryptonews.com/news/feed/
  5. Bitcoin Magazine RSS  — https://bitcoinmagazine.com/feed
  6. CryptoCompare API     — https://min-api.cryptocompare.com (free tier)
  7. Reddit r/CryptoCurrency — public JSON API (no auth)
  8. Google News RSS       — https://news.google.com/rss/search (per coin)
  9. SearXNG Metasearch    — optional self-hosted open-source search engine (SEARXNG_URL)

Every scraped news item preserves:
  {title, url, source, publishedAt, sentiment, score}
so clicking any headline in the UI opens the real source article.

Token-saving architecture:
  - Headline-hash caching (SHA-256): never re-scores identical headlines.
  - Enhanced crypto/macro lexicon + phrase bigrams scores every article at $0 tokens.
  - In 'eco' (default) and 'local_only' modes, sentiment uses $0 cloud LLM tokens.
  - In 'full' mode, LLM is only invoked when the headline hash changes, within budget.
"""
from __future__ import annotations
import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
import json
import logging
import re
import time
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET
from typing import Optional

import aiohttp

from shared.config import cfg

log = logging.getLogger("sentiment")

# ── Enhanced Crypto & Macro Lexicon (zero-token local financial scorer) ───────
_POSITIVE = {
    "surge", "surges", "surging", "rally", "rallies", "rallying", "bullish", "bull",
    "gain", "gains", "adoption", "upgrade", "breakout", "support", "recovery",
    "rebound", "rebounds", "ath", "record", "milestone", "partnership", "launch",
    "launches", "listing", "approval", "approved", "approves", "institutional",
    "investment", "inflow", "inflows", "buy", "bought", "buying", "accumulate",
    "accumulation", "long", "pump", "green", "positive", "growth", "profit",
    "profitable", "strong", "strength", "advance", "advancing", "climb", "climbs",
    "rise", "rises", "rising", "soar", "soars", "soaring", "boost", "boosted",
    "optimism", "optimistic", "confidence", "etf", "integration", "mainstream",
    "treasury", "reserve", "easing", "clarity", "expansion", "outperform",
}
_NEGATIVE = {
    "crash", "crashes", "crashing", "bearish", "bear", "hack", "hacked", "hacks",
    "exploit", "exploited", "ban", "banned", "bans", "lawsuit", "sues", "sued",
    "dump", "dumped", "dumping", "fear", "decline", "declining", "sell-off",
    "selloff", "plunge", "plunges", "plunging", "drop", "drops", "dropped",
    "fall", "falls", "falling", "collapse", "collapsed", "loss", "losses",
    "lose", "losing", "short", "red", "down", "negative", "weak", "weakness",
    "concern", "concerns", "worry", "worried", "panic", "scam", "fraud", "rug",
    "rugpull", "liquidation", "liquidated", "liquidations", "penalty", "fine",
    "fined", "prison", "arrested", "investigation", "warning", "risk", "crackdown",
    "delist", "delisted", "outflow", "outflows", "bankruptcy", "insolvent",
    "sanction", "sanctions", "tariff", "tariffs", "recession", "probe", "subpoena",
}
_STRONG_POS = {"ath", "etf", "institutional", "approval", "approved", "mainstream", "inflows"}
_STRONG_NEG = {"hack", "hacked", "exploit", "lawsuit", "ban", "banned", "scam", "fraud", "rug", "bankruptcy", "insolvent"}

# Multi-word crypto/macro phrases (checked before single words for higher accuracy)
_PHRASE_WEIGHTS: list[tuple[str, float, str]] = [
    ("all-time high", 2.5, "+all-time-high"),
    ("all time high", 2.5, "+all-time-high"),
    ("spot etf", 2.0, "+spot-etf"),
    ("etf approval", 2.5, "+etf-approval"),
    ("etf inflow", 2.0, "+etf-inflow"),
    ("etf outflow", -2.0, "-etf-outflow"),
    ("rate cut", 1.8, "+rate-cut"),
    ("rate hike", -1.8, "-rate-hike"),
    ("higher interest rates", -1.5, "-higher-rates"),
    ("401(k)", 1.5, "+401k-adoption"),
    ("strategic reserve", 2.0, "+strategic-reserve"),
    ("sec approves", 2.5, "+sec-approves"),
    ("sec sues", -2.5, "-sec-sues"),
    ("exchange hack", -2.5, "-exchange-hack"),
    ("crypto hack", -2.0, "-crypto-hack"),
    ("short squeeze", 1.8, "+short-squeeze"),
    ("stablecoin launch", 1.5, "+stablecoin-launch"),
    ("eu sanctions", -1.8, "-eu-sanctions"),
    ("market crash", -2.5, "-market-crash"),
    ("bull run", 2.0, "+bull-run"),
    ("bear market", -1.8, "-bear-market"),
]

# ── In-memory caches ──────────────────────────────────────────────────────────
# {base_symbol: {"items": list[dict], "headlines": list[str], "ts": float}}
_cache: dict[str, dict] = {}
# {base_symbol: {"hash": str, "result": dict, "ts": float}}
_sentiment_cache: dict[str, dict] = {}


def _safe_url(url: Optional[str]) -> str:
    if not url:
        return ""
    u = html.unescape(url.strip())
    if u.startswith("http://") or u.startswith("https://"):
        return u
    return ""


def _parse_pub_date(raw: Optional[str]) -> str:
    if not raw:
        return ""
    s = raw.strip()
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return s[:32]


def _score_single_headline(title: str) -> tuple[float, list[str]]:
    """Compute local zero-token sentiment score and matched terms for one headline."""
    t_lower = title.lower()
    score = 0.0
    hits: list[str] = []

    for phrase, weight, tag in _PHRASE_WEIGHTS:
        if phrase in t_lower:
            score += weight
            hits.append(tag)

    words = re.findall(r"\b[a-z0-9\-]+\b", t_lower)
    for i, w in enumerate(words):
        negated = (
            (i > 0 and words[i - 1] in {"not", "no", "never", "without", "despite", "fails", "rejects"})
            or (i > 1 and words[i - 2] in {"not", "never", "fails"})
        )
        mult = -1.0 if negated else 1.0
        if w in _STRONG_NEG:
            score -= 2.0 * mult
            hits.append(f"-{w}(strong)")
        elif w in _STRONG_POS:
            score += 2.0 * mult
            hits.append(f"+{w}(strong)")
        elif w in _NEGATIVE:
            score -= 1.0 * mult
            hits.append(f"-{w}")
        elif w in _POSITIVE:
            score += 1.0 * mult
            hits.append(f"+{w}")

    return score, hits


def _annotate_item(item: dict) -> dict:
    s, _ = _score_single_headline(item["title"])
    norm = max(-1.0, min(1.0, s / 3.0))
    label = "BULLISH" if norm > 0.18 else "BEARISH" if norm < -0.18 else "NEUTRAL"
    return {
        "title": item["title"],
        "url": item["url"],
        "source": item["source"],
        "publishedAt": item.get("publishedAt", ""),
        "sentiment": label,
        "score": round(norm, 3),
    }


# ── RSS Parsing (preserves title + direct URL + source + date) ────────────────
_RSS_SOURCES = [
    ("CoinDesk",        "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("CoinTelegraph",   "https://cointelegraph.com/rss"),
    ("Decrypt",         "https://decrypt.co/feed"),
    ("CryptoNews",      "https://cryptonews.com/news/feed/"),
    ("BitcoinMagazine", "https://bitcoinmagazine.com/feed"),
]


def _parse_rss_items(xml_text: str, source_name: str, limit: int = 20) -> list[dict]:
    """Extract {title, url, source, publishedAt} from an RSS/Atom feed XML string."""
    items: list[dict] = []
    try:
        root = ET.fromstring(xml_text)
        for item in root.iter("item"):
            title_el = item.find("title")
            link_el = item.find("link")
            date_el = item.find("pubDate")
            src_el = item.find("source")
            if title_el is None or not title_el.text:
                continue
            title = html.unescape(title_el.text.strip())
            url = _safe_url(link_el.text if link_el is not None else "")
            src = (src_el.text.strip() if src_el is not None and src_el.text else source_name)
            pub = _parse_pub_date(date_el.text if date_el is not None else "")
            if title:
                items.append({"title": title, "url": url, "source": src, "publishedAt": pub})
                if len(items) >= limit:
                    break

        if not items:
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            for entry in root.findall("atom:entry", ns):
                title_el = entry.find("atom:title", ns)
                link_el = entry.find("atom:link", ns)
                date_el = entry.find("atom:updated", ns) or entry.find("atom:published", ns)
                if title_el is None or not title_el.text:
                    continue
                title = html.unescape(title_el.text.strip())
                href = link_el.attrib.get("href", "") if link_el is not None else ""
                url = _safe_url(href or (link_el.text if link_el is not None else ""))
                pub = _parse_pub_date(date_el.text if date_el is not None else "")
                items.append({"title": title, "url": url, "source": source_name, "publishedAt": pub})
                if len(items) >= limit:
                    break
    except ET.ParseError:
        titles = re.findall(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", xml_text)[:limit]
        links = re.findall(r"<link>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</link>", xml_text)[:limit]
        for idx, t in enumerate(titles):
            u = _safe_url(links[idx] if idx < len(links) else "")
            items.append({"title": html.unescape(t.strip()), "url": u, "source": source_name, "publishedAt": ""})
    return items


def _coin_relevant(items: list[dict], base: str) -> list[dict]:
    """Filter news items relevant to the given coin (prefer coin-specific matches first)."""
    base_l = base.lower()
    aliases = {
        "BTC": ["bitcoin", "btc", "satoshi"],
        "ETH": ["ethereum", "eth", "ether", "vitalik"],
        "SOL": ["solana", "sol"],
        "BNB": ["binance", "bnb"],
        "XRP": ["ripple", "xrp"],
        "ADA": ["cardano", "ada"],
        "DOGE": ["dogecoin", "doge", "musk"],
        "AVAX": ["avalanche", "avax"],
        "LINK": ["chainlink", "link"],
        "DOT": ["polkadot", "dot"],
        "MATIC": ["polygon", "matic"],
        "LTC": ["litecoin", "ltc"],
    }
    search_terms = aliases.get(base.upper(), [base_l])
    general_terms = ["crypto", "defi", "blockchain", "web3", "token", "coin", "market", "fed", "sec", "etf"]

    specific: list[dict] = []
    general: list[dict] = []
    for item in items:
        t = item["title"].lower()
        if any(term in t for term in search_terms):
            specific.append(item)
        elif any(term in t for term in general_terms):
            general.append(item)
    return (specific + general) or items


# ── Individual scrapers ───────────────────────────────────────────────────────

async def _fetch_rss(session: aiohttp.ClientSession, name: str, url: str) -> list[dict]:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            if resp.status != 200:
                return []
            text = await resp.text(errors="ignore")
            return _parse_rss_items(text, name)
    except Exception as e:
        log.debug(f"RSS {name} failed: {e}")
        return []


async def _fetch_cryptocompare(
    session: aiohttp.ClientSession, base: str, limit: int = 10
) -> list[dict]:
    try:
        url = f"https://min-api.cryptocompare.com/data/v2/news/?categories={base}&lang=EN"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            data = await resp.json()
            out: list[dict] = []
            for d in data.get("Data", [])[:limit]:
                title = (d.get("title") or "").strip()
                link = _safe_url(d.get("url") or d.get("guid"))
                src = (d.get("source_info", {}) or {}).get("name") or d.get("source") or "CryptoCompare"
                pub_ts = d.get("published_on")
                pub = (
                    datetime.fromtimestamp(int(pub_ts), tz=timezone.utc).isoformat()
                    if pub_ts
                    else ""
                )
                if title:
                    out.append({"title": title, "url": link, "source": str(src), "publishedAt": pub})
            return out
    except Exception as e:
        log.debug(f"CryptoCompare news failed: {e}")
        return []


async def _fetch_reddit(session: aiohttp.ClientSession, limit: int = 10) -> list[dict]:
    try:
        url = "https://www.reddit.com/r/CryptoCurrency/hot.json?limit=25"
        headers = {"User-Agent": "NeuroTrade/2.0 (crypto news aggregator)"}
        async with session.get(
            url, headers=headers, timeout=aiohttp.ClientTimeout(total=6)
        ) as resp:
            data = await resp.json()
            posts = data.get("data", {}).get("children", [])
            out: list[dict] = []
            for p in posts:
                d = p.get("data", {})
                if d.get("stickied"):
                    continue
                title = (d.get("title") or "").strip()
                permalink = d.get("permalink") or ""
                link = _safe_url(d.get("url")) or _safe_url(f"https://www.reddit.com{permalink}")
                created = d.get("created_utc")
                pub = (
                    datetime.fromtimestamp(float(created), tz=timezone.utc).isoformat()
                    if created
                    else ""
                )
                if title:
                    out.append({"title": title, "url": link, "source": "Reddit r/CC", "publishedAt": pub})
                if len(out) >= limit:
                    break
            return out
    except Exception as e:
        log.debug(f"Reddit fetch failed: {e}")
        return []


async def _fetch_google_news(
    session: aiohttp.ClientSession, query: str, limit: int = 8
) -> list[dict]:
    try:
        q = quote_plus(f"{query} crypto")
        url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            text = await resp.text(errors="ignore")
            return _parse_rss_items(text, "Google News", limit)
    except Exception as e:
        log.debug(f"Google News failed: {e}")
        return []


async def _fetch_searxng(
    session: aiohttp.ClientSession, query: str, limit: int = 10
) -> list[dict]:
    """Query self-hosted open-source SearXNG metasearch engine ($0, no API key)."""
    if not cfg.searxng_url:
        return []
    try:
        q = quote_plus(query)
        url = f"{cfg.searxng_url}/search?q={q}&categories=news&format=json"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
            out: list[dict] = []
            for r in (data.get("results") or [])[:limit]:
                title = (r.get("title") or "").strip()
                link = _safe_url(r.get("url"))
                engine = r.get("engine") or "SearXNG"
                pub = _parse_pub_date(r.get("publishedDate") or "")
                if title and link:
                    out.append({"title": title, "url": link, "source": f"SearXNG/{engine}", "publishedAt": pub})
            return out
    except Exception as e:
        log.debug(f"SearXNG search failed: {e}")
        return []


# ── Main news aggregators ─────────────────────────────────────────────────────

async def fetch_news_items(
    symbol: str,
    limit: Optional[int] = None,
    query: Optional[str] = None,
    refresh: bool = False,
) -> list[dict]:
    """Scrape free crypto news + optional SearXNG metasearch concurrently.

    Returns list of {title, url, source, publishedAt, sentiment, score}.
    """
    limit = limit or cfg.news_max_headlines
    base = symbol.split("/")[0].upper()
    coin_name = {
        "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana",
        "BNB": "BNB Binance", "XRP": "XRP Ripple", "ADA": "Cardano",
        "DOGE": "Dogecoin", "AVAX": "Avalanche", "LINK": "Chainlink",
        "DOT": "Polkadot", "MATIC": "Polygon MATIC", "LTC": "Litecoin",
    }.get(base, base)

    custom_q = (query or "").strip()
    cache_key = f"{base}:{custom_q.lower()}" if custom_q else base

    if not refresh:
        cached = _cache.get(cache_key)
        if cached and (time.time() - cached["ts"]) < cfg.news_cache_ttl:
            return cached["items"][:limit]

    search_phrase = custom_q if custom_q else f"{coin_name} crypto"
    connector = aiohttp.TCPConnector(limit=12, ttl_dns_cache=300)
    async with aiohttp.ClientSession(connector=connector) as session:
        tasks = [
            *[_fetch_rss(session, name, url) for name, url in _RSS_SOURCES],
            _fetch_cryptocompare(session, base),
            _fetch_reddit(session),
            _fetch_google_news(session, custom_q or coin_name),
        ]
        if cfg.searxng_url:
            tasks.append(_fetch_searxng(session, search_phrase))
        results = await asyncio.gather(*tasks, return_exceptions=True)

    all_items: list[dict] = []
    for r in results:
        if isinstance(r, list):
            all_items.extend(r)

    # Deduplicate by normalized title, preferring items that have a valid clickable URL
    seen: dict[str, dict] = {}
    ordered_keys: list[str] = []
    for item in all_items:
        title = item.get("title", "").strip()
        if len(title) <= 15:
            continue
        key = re.sub(r"\s+", " ", title.lower())
        if key not in seen:
            seen[key] = item
            ordered_keys.append(key)
        elif not seen[key].get("url") and item.get("url"):
            seen[key] = item

    deduped = [seen[k] for k in ordered_keys]

    if custom_q:
        ql = custom_q.lower()
        q_tokens = [w for w in re.findall(r"\w+", ql) if len(w) > 1]
        matched = [
            it for it in deduped
            if ql in it["title"].lower() or any(tok in it["title"].lower() for tok in q_tokens)
        ]
        relevant = matched or deduped
    else:
        relevant = _coin_relevant(deduped, base)

    annotated = [_annotate_item(it) for it in relevant]

    # Preserve last non-empty cached articles if a transient network/RSS timeout returns 0 items
    prev_cached = _cache.get(cache_key)
    if not annotated and prev_cached and prev_cached.get("items"):
        log.warning(f"[sentiment] {cache_key}: transient 0-item scrape — keeping {len(prev_cached['items'])} cached items")
        return prev_cached["items"][:limit]

    log.info(
        f"[sentiment] {cache_key}: scraped {len(all_items)} raw → "
        f"{len(deduped)} unique → {len(annotated)} relevant"
    )

    _cache[cache_key] = {
        "items": annotated,
        "headlines": [it["title"] for it in annotated],
        "ts": time.time(),
    }
    return annotated[:limit]


async def fetch_headlines(symbol: str, limit: Optional[int] = None) -> list[str]:
    """Backward-compatible wrapper returning headline strings."""
    items = await fetch_news_items(symbol, limit=limit)
    return [it["title"] for it in items]


# ── Smart Local Zero-Token Financial Scorer ───────────────────────────────────

def _lexicon_score(headlines: list[str]) -> dict:
    """Zero-token crypto/macro lexicon + phrase scorer."""
    total_score = 0.0
    all_hits: list[str] = []

    for h in headlines:
        s, hits = _score_single_headline(h)
        total_score += s
        all_hits.extend(hits)

    n = max(len(headlines), 1)
    norm_score = max(-1.0, min(1.0, total_score / (n * 2.2)))
    confidence = min(0.85, 0.30 + abs(norm_score) * 0.58)
    hits_str = ", ".join(all_hits[:8]) if all_hits else "neutral headline mix"

    return {
        "signal": float(norm_score),
        "confidence": float(confidence),
        "rationale": f"[local-lexicon $0] [{hits_str}] across {n} headlines (score={total_score:+.1f})",
    }


def _headlines_hash(headlines: list[str]) -> str:
    joined = "\n".join(h.strip().lower() for h in headlines[:10])
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


# ── Main entry point ──────────────────────────────────────────────────────────

async def score(symbol: str) -> dict:
    """Scrape news + score sentiment with headline-hash caching & zero-token Eco gating."""
    from services.trade.agents.llm_client import chat_json, record_saved

    items = await fetch_news_items(symbol, limit=10)
    headlines = [it["title"] for it in items]
    if not headlines:
        return {"signal": 0.0, "confidence": 0.2, "rationale": "No news scraped — neutral stance."}

    base = symbol.split("/")[0].upper()
    h_hash = _headlines_hash(headlines)
    mode = (cfg.llm_cost_mode or "eco").lower().strip()

    # 1. Headline-hash cache hit → 0 LLM calls, 0 tokens!
    cached_sent = _sentiment_cache.get(base)
    if (
        cached_sent
        and cached_sent["hash"] == h_hash
        and cached_sent.get("mode") == mode
        and (time.time() - cached_sent["ts"]) < cfg.sentiment_cache_ttl
    ):
        record_saved("sentiment_hash_cache")
        return dict(cached_sent["result"])

    # 2. In 'eco' (default) or 'local_only' mode, score headlines locally for $0 tokens!
    if mode in ("eco", "local_only") or (cfg.llm_provider or "none").lower() == "none":
        res = _lexicon_score(headlines)
        record_saved("sentiment_local_zero_token")
        _sentiment_cache[base] = {"hash": h_hash, "mode": mode, "result": res, "ts": time.time()}
        return dict(res)

    # 3. Full mode (only runs when headlines actually changed!) — compact prompt + strict output cap
    system_msg = (
        'Crypto sentiment scorer. Return ONLY JSON: '
        '{"score":<-1..1>,"confidence":<0..1>,"reason":"<max 18 words>"}'
    )
    user_msg = f"{base}:\n" + "\n".join(f"- {h[:110]}" for h in headlines[:8])
    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user",   "content": user_msg},
    ]

    llm_text, provider = await chat_json(
        messages,
        tag=f"sentiment:{symbol}",
        ollama_timeout=15,
        max_output_tokens=120,
    )
    if llm_text:
        try:
            raw = llm_text[llm_text.find("{") : llm_text.rfind("}") + 1]
            obj = json.loads(raw)
            res = {
                "signal": max(-1.0, min(1.0, float(obj.get("score", 0.0)))),
                "confidence": max(0.0, min(1.0, float(obj.get("confidence", 0.5)))),
                "rationale": f"[{provider}] {obj.get('reason', 'LLM analysis')}",
            }
            _sentiment_cache[base] = {"hash": h_hash, "mode": mode, "result": res, "ts": time.time()}
            return dict(res)
        except (json.JSONDecodeError, ValueError, KeyError) as e:
            log.warning(f"[sentiment] {provider} JSON parse failed for {symbol}: {e} — using lexicon fallback")

    res = _lexicon_score(headlines)
    _sentiment_cache[base] = {"hash": h_hash, "mode": mode, "result": res, "ts": time.time()}
    return dict(res)
