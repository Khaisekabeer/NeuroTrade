"""Sentiment Agent — multi-source crypto news scraper + intelligent sentiment scoring.

News sources scraped (no API key needed):
  1. CoinDesk RSS          — https://www.coindesk.com/arc/outboundfeeds/rss/
  2. CoinTelegraph RSS     — https://cointelegraph.com/rss
  3. Decrypt RSS           — https://decrypt.co/feed
  4. Crypto News RSS       — https://cryptonews.com/news/feed/
  5. Bitcoin Magazine RSS  — https://bitcoinmagazine.com/feed
  6. Reddit r/CryptoCurrency — public JSON API (no auth)
  7. CryptoCompare API     — https://min-api.cryptocompare.com (free tier)
  8. Google News RSS       — https://news.google.com/rss/search (per coin)

LLM scoring (optional, degrades gracefully):
  - DeepSeek (FREE $0.50 credit, recommended)
  - OpenAI (paid, most reliable)
  - Smart lexicon (always-on fallback — no LLM needed)
"""
from __future__ import annotations
import asyncio
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from typing import Optional
import aiohttp
from config import cfg

log = logging.getLogger("sentiment")

# ── Lexicon for fallback scoring ───────────────────────────────────────────────
_POSITIVE = {
    "surge", "rally", "bullish", "bull", "gain", "gains", "adoption", "upgrade",
    "breakout", "support", "recovery", "rebound", "ATH", "record", "milestone",
    "partnership", "launch", "listing", "approval", "legal", "institutional",
    "investment", "buy", "bought", "long", "pump", "moon", "green", "up",
    "positive", "growth", "profit", "profitable", "strong", "strength", "advance",
    "advancing", "climb", "climbing", "rise", "rising", "soar", "soaring",
    "boost", "boosted", "optimism", "optimistic", "confidence", "confident",
    "etf", "integration", "mainstream", "regulation", "regulated",
}
_NEGATIVE = {
    "crash", "bearish", "bear", "hack", "hacked", "exploit", "ban", "banned",
    "lawsuit", "dump", "dumped", "fear", "decline", "declining", "sell-off",
    "selloff", "plunge", "plunging", "drop", "dropped", "fall", "falling",
    "collapse", "collapsed", "loss", "losses", "lose", "losing", "short",
    "red", "down", "negative", "weak", "weakness", "concern", "worry",
    "worried", "panic", "crash", "scam", "fraud", "rug", "rugpull",
    "liquidation", "liquidated", "penalty", "fine", "prison", "arrested",
    "SEC", "investigation", "warning", "risk", "volatile", "volatility",
    "regulation", "crackdown", "delist", "delisted",
}
_STRONG_POS = {"ATH", "etf", "institutional", "approval", "mainstream"}
_STRONG_NEG = {"hack", "hacked", "exploit", "lawsuit", "ban", "scam", "fraud", "rug"}

# ── News cache (in-memory, per symbol) ────────────────────────────────────────
_cache: dict[str, dict] = {}  # {symbol: {headlines, score, ts}}


def _cache_key(symbol: str) -> str:
    return symbol.split("/")[0].upper()


# ── RSS Parsing ───────────────────────────────────────────────────────────────
_RSS_SOURCES = [
    ("CoinDesk",        "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("CoinTelegraph",   "https://cointelegraph.com/rss"),
    ("Decrypt",         "https://decrypt.co/feed"),
    ("CryptoNews",      "https://cryptonews.com/news/feed/"),
    ("BitcoinMagazine", "https://bitcoinmagazine.com/feed"),
]


def _parse_rss_titles(xml_text: str, limit: int = 20) -> list[str]:
    """Extract <title> items from an RSS/Atom feed XML string."""
    titles: list[str] = []
    try:
        root = ET.fromstring(xml_text)
        # Standard RSS
        for item in root.iter("item"):
            title_el = item.find("title")
            if title_el is not None and title_el.text:
                titles.append(title_el.text.strip())
                if len(titles) >= limit:
                    break
        # Atom fallback
        if not titles:
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            for entry in root.findall("atom:entry", ns):
                title_el = entry.find("atom:title", ns)
                if title_el is not None and title_el.text:
                    titles.append(title_el.text.strip())
                    if len(titles) >= limit:
                        break
    except ET.ParseError:
        # Try a quick regex extraction as last resort
        titles = re.findall(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", xml_text)[:limit]
    return titles


def _coin_relevant(titles: list[str], base: str) -> list[str]:
    """Filter headlines relevant to the given coin."""
    base_l = base.lower()
    # Common alternative names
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
    # General crypto terms — keep even if no specific coin match
    general_terms = ["crypto", "defi", "blockchain", "nft", "web3", "token", "coin", "market"]

    relevant = []
    for title in titles:
        t = title.lower()
        if any(term in t for term in search_terms) or any(term in t for term in general_terms):
            relevant.append(title)
    return relevant or titles  # if nothing matches, return all (general market news)


# ── Individual scrapers ───────────────────────────────────────────────────────

async def _fetch_rss(session: aiohttp.ClientSession, name: str, url: str) -> list[str]:
    """Fetch and parse a single RSS feed."""
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            if resp.status != 200:
                return []
            text = await resp.text(errors="ignore")
            return _parse_rss_titles(text)
    except Exception as e:
        log.debug(f"RSS {name} failed: {e}")
        return []


async def _fetch_cryptocompare(
    session: aiohttp.ClientSession, base: str, limit: int = 10
) -> list[str]:
    """CryptoCompare free news API — no key needed."""
    try:
        url = f"https://min-api.cryptocompare.com/data/v2/news/?categories={base}&lang=EN"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            data = await resp.json()
            return [d["title"] for d in data.get("Data", [])[:limit]]
    except Exception as e:
        log.debug(f"CryptoCompare news failed: {e}")
        return []


async def _fetch_reddit(session: aiohttp.ClientSession, limit: int = 10) -> list[str]:
    """Fetch top posts from r/CryptoCurrency (no auth)."""
    try:
        url = "https://www.reddit.com/r/CryptoCurrency/hot.json?limit=25"
        headers = {"User-Agent": "NeuroTrade/2.0 (crypto news aggregator)"}
        async with session.get(
            url, headers=headers, timeout=aiohttp.ClientTimeout(total=6)
        ) as resp:
            data = await resp.json()
            posts = data.get("data", {}).get("children", [])
            return [p["data"]["title"] for p in posts[:limit] if not p["data"].get("stickied")]
    except Exception as e:
        log.debug(f"Reddit fetch failed: {e}")
        return []


async def _fetch_google_news(
    session: aiohttp.ClientSession, query: str, limit: int = 6
) -> list[str]:
    """Google News RSS — free, no auth."""
    try:
        q = query.replace(" ", "+")
        url = f"https://news.google.com/rss/search?q={q}+crypto&hl=en-US&gl=US&ceid=US:en"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            text = await resp.text(errors="ignore")
            return _parse_rss_titles(text, limit)
    except Exception as e:
        log.debug(f"Google News failed: {e}")
        return []


# ── Main headline aggregator ──────────────────────────────────────────────────

async def fetch_headlines(symbol: str, limit: int = None) -> list[str]:
    """
    Scrape crypto news from 8 sources concurrently.
    Returns deduplicated, coin-relevant headlines sorted by source quality.
    Results are cached for cfg.news_cache_ttl seconds.
    """
    limit = limit or cfg.news_max_headlines
    base = symbol.split("/")[0].upper()
    coin_name = {
        "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana",
        "BNB": "BNB Binance", "XRP": "XRP Ripple", "ADA": "Cardano",
        "DOGE": "Dogecoin", "AVAX": "Avalanche", "LINK": "Chainlink",
        "DOT": "Polkadot", "MATIC": "Polygon MATIC", "LTC": "Litecoin",
    }.get(base, base)

    # Check cache
    cached = _cache.get(base)
    if cached and (time.time() - cached["ts"]) < cfg.news_cache_ttl:
        log.debug(f"[sentiment] Using cached headlines for {base} ({len(cached['headlines'])} items)")
        return cached["headlines"][:limit]

    connector = aiohttp.TCPConnector(limit=12, ttl_dns_cache=300)
    async with aiohttp.ClientSession(connector=connector) as session:
        tasks = [
            # 1-5: RSS feeds
            *[_fetch_rss(session, name, url) for name, url in _RSS_SOURCES],
            # 6: CryptoCompare
            _fetch_cryptocompare(session, base),
            # 7: Reddit
            _fetch_reddit(session),
            # 8: Google News (coin-specific)
            _fetch_google_news(session, coin_name),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

    all_headlines: list[str] = []
    for r in results:
        if isinstance(r, list):
            all_headlines.extend(r)

    # Deduplicate (case-insensitive, first-seen wins)
    seen: set[str] = set()
    deduped: list[str] = []
    for h in all_headlines:
        key = re.sub(r"\s+", " ", h.lower().strip())
        if key not in seen and len(h) > 15:
            seen.add(key)
            deduped.append(h)

    # Filter to coin-relevant
    relevant = _coin_relevant(deduped, base)

    log.info(
        f"[sentiment] {base}: scraped {len(all_headlines)} raw → "
        f"{len(deduped)} unique → {len(relevant)} relevant"
    )

    # Cache
    _cache[base] = {"headlines": relevant, "ts": time.time()}
    return relevant[:limit]


# ── LLM Scoring ──────────────────────────────────────────────────────────────

async def _call_ollama(messages: list) -> str:
    """Call local Ollama API (llama3 or any installed model)."""
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{cfg.ollama_url}/api/chat",
            json={
                "model":   cfg.ollama_model,
                "messages": messages,
                "stream":  False,
                "options": {"temperature": 0.1},
            },
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status != 200:
                raise Exception(f"Ollama error {resp.status}: {await resp.text()}")
            data = await resp.json()
            return data.get("message", {}).get("content", "")


async def _call_deepseek(messages: list) -> str:
    """Call DeepSeek's OpenAI-compatible API (free tier, $0.50 credit)."""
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
                "max_tokens": 150,
                "stream": False,
            },
            timeout=aiohttp.ClientTimeout(total=15),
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
                "Content-Type": "application/json",
            },
            json={
                "model": cfg.llm_model,
                "messages": messages,
                "temperature": 0.1,
                "max_tokens": 150,
            },
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                raise Exception(f"OpenAI error {resp.status}: {await resp.text()}")
            data = await resp.json()
            return data["choices"][0]["message"]["content"]


# ── Smart Lexicon (no LLM needed) ────────────────────────────────────────────

def _lexicon_score(headlines: list[str]) -> dict:
    """
    Advanced lexicon-based sentiment scoring. No LLM required.
    - Weighs strong words 2x
    - Penalises negation patterns (e.g. "not bullish")
    - Returns normalized score in [-1, 1]
    """
    score = 0.0
    word_hits: list[str] = []

    for headline in headlines:
        words = re.findall(r"\b\w+\b", headline.lower())
        # Check for negation context
        for i, w in enumerate(words):
            negated = i > 0 and words[i - 1] in {"not", "no", "never", "without", "despite"}
            multiplier = -1 if negated else 1

            if w in _STRONG_NEG:
                score -= 2.0 * multiplier
                word_hits.append(f"-{w}(strong)")
            elif w in _STRONG_POS:
                score += 2.0 * multiplier
                word_hits.append(f"+{w}(strong)")
            elif w in _NEGATIVE:
                score -= 1.0 * multiplier
                word_hits.append(f"-{w}")
            elif w in _POSITIVE:
                score += 1.0 * multiplier
                word_hits.append(f"+{w}")

    n = max(len(headlines), 1)
    norm_score = max(-1.0, min(1.0, score / (n * 2.0)))
    confidence = min(0.85, 0.3 + abs(norm_score) * 0.6)
    hits_str = ", ".join(word_hits[:8]) if word_hits else "no signal words"

    return {
        "signal": float(norm_score),
        "confidence": float(confidence),
        "rationale": f"Lexicon [{hits_str}] from {n} headlines (score={score:.1f})",
    }


# ── Main entry point ──────────────────────────────────────────────────────────

async def score(symbol: str) -> dict:
    """
    Scrape news + score sentiment. Returns {signal: -1..1, confidence: 0..1, rationale: str}.
    Gracefully degrades: LLM → lexicon → neutral.
    """
    headlines = await fetch_headlines(symbol)
    if not headlines:
        return {"signal": 0.0, "confidence": 0.2, "rationale": "No news scraped — neutral stance."}

    system_msg = (
        "You are a professional crypto market analyst. "
        "Given news headlines, return ONLY valid JSON with keys: "
        '{"score": <float -1.0 to 1.0>, "confidence": <float 0.0 to 1.0>, "reason": "<one sentence>"}. '
        "Score +1 = very bullish, -1 = very bearish, 0 = neutral."
    )
    user_msg = (
        f"Coin: {symbol}\nHeadlines:\n"
        + "\n".join(f"- {h}" for h in headlines[:10])
    )
    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user",   "content": user_msg},
    ]

    # Try LLM providers in preference order: ollama → deepseek → openai → lexicon
    llm_text: Optional[str] = None
    try:
        if cfg.llm_provider == "ollama":
            llm_text = await _call_ollama(messages)
        elif cfg.llm_provider == "deepseek" and cfg.deepseek_api_key:
            llm_text = await _call_deepseek(messages)
        elif cfg.llm_provider == "openai" and cfg.openai_api_key:
            llm_text = await _call_openai(messages)
    except Exception as e:
        log.warning(f"[sentiment] LLM call failed for {symbol}: {e} — using lexicon fallback")

    if llm_text:
        try:
            raw = llm_text[llm_text.find("{") : llm_text.rfind("}") + 1]
            obj = json.loads(raw)
            return {
                "signal": max(-1.0, min(1.0, float(obj.get("score", 0.0)))),
                "confidence": max(0.0, min(1.0, float(obj.get("confidence", 0.5)))),
                "rationale": obj.get("reason", "LLM analysis"),
            }
        except (json.JSONDecodeError, ValueError, KeyError) as e:
            log.warning(f"[sentiment] LLM JSON parse failed: {e} — using lexicon fallback")

    # Smart lexicon always runs as final fallback
    return _lexicon_score(headlines)
