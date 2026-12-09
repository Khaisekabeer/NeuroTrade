"""Dynamic Market Data & Symbol Discovery for the Portfolio Optimizer.

Zero hardcoded tickers, presets, benchmarks, or risk-free rates:
  - Discovers live baskets, tickers, search results, metadata, benchmarks, and
    risk-free Treasury yields directly from Yahoo Finance (`yfinance`).
  - Discovers live markets, tickers, search results, and daily OHLCV history
    directly from configured/added exchanges (Bitget, Binance, Bybit, etc. via
    CCXT) and the active trading engine watchlist.
  - Supports multi-source alignment so Yahoo Finance assets and connected
    exchange pairs can be optimized individually or together.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import sys
import time
from typing import Any, Optional

import ccxt.async_support as ccxt
import pandas as pd

from shared.config import cfg
from shared.database import db

log = logging.getLogger("service.portfolio.sources")

# ── In-memory TTL cache ───────────────────────────────────────────────────────
_CACHE: dict[str, tuple[float, Any]] = {}
_META_CACHE: dict[str, tuple[float, dict]] = {}


def _cache_get(key: str, ttl: float) -> Any:
    hit = _CACHE.get(key)
    if hit and (time.time() - hit[0]) < ttl:
        return hit[1]
    return None


def _cache_set(key: str, value: Any) -> Any:
    _CACHE[key] = (time.time(), value)
    return value


def _remember_meta(item: dict) -> None:
    sym = str(item.get("symbol") or "").strip().upper()
    if not sym:
        return
    prev = _META_CACHE.get(sym)
    merged = dict(prev[1]) if prev else {}
    for k in ("symbol", "name", "market", "exchange", "assetClass", "currency", "source"):
        val = item.get(k)
        if val:
            merged[k] = val
    merged["symbol"] = sym
    _META_CACHE[sym] = (time.time(), merged)


def _get_cached_meta(symbol: str, ttl: float = 900.0) -> Optional[dict]:
    hit = _META_CACHE.get(symbol.strip().upper())
    if hit and (time.time() - hit[0]) < ttl:
        return dict(hit[1])
    return None


def clear_caches() -> None:
    """Clear all discovery/metadata caches (useful for forced refresh and tests)."""
    _CACHE.clear()
    _META_CACHE.clear()


# ── Safe runtime / DB introspection ───────────────────────────────────────────

def _get_engine_watchlist() -> list[str]:
    """Read live user-added watchlist symbols from the running trade engine, if already loaded."""
    try:
        runtime = sys.modules.get("shared.runtime")
        if runtime is None:
            return []
        syms = list(getattr(runtime.engine, "symbols", []) or [])
        return [s.strip().upper() for s in syms if isinstance(s, str) and s.strip()]
    except Exception:
        return []


def _get_portfolio_capital() -> float:
    """Read live portfolio equity/capital from runtime (if loaded) or DB."""
    try:
        runtime = sys.modules.get("shared.runtime")
        if runtime is not None:
            eq = float(runtime.ui_state.get("portfolio", {}).get("equity") or 0)
            if eq > 0:
                return round(eq, 2)
    except Exception:
        pass
    try:
        p = db.load_portfolio()
        if p:
            cash = float(p.get("cash_balance") or p.get("starting_capital") or 0)
            if cash > 0:
                return round(cash, 2)
    except Exception:
        pass
    return float(cfg.starting_capital)


def _is_ccxt_exchange(code: str) -> bool:
    c = (code or "").strip().lower()
    return bool(c) and hasattr(ccxt, c)


def _get_credential_for_exchange(exchange_code: str) -> Optional[dict]:
    """Look up decrypted credentials for a specific exchange if saved in DB."""
    code = (exchange_code or "").strip().lower()
    if not code:
        return None
    try:
        active = db.get_active_credential_decrypted()
        if active and active.get("exchange_code", "").lower() == code:
            return active
    except Exception:
        pass
    # Also check any non-active saved credential for this exchange
    try:
        from shared.database import decrypt_secret
        with db._conn() as c:
            row = c.execute(
                "SELECT * FROM exchange_credentials WHERE lower(exchange_code) = ? ORDER BY is_active DESC, created_at DESC LIMIT 1",
                (code,),
            ).fetchone()
        if row:
            return {
                "id": row["id"],
                "exchange_code": row["exchange_code"],
                "label": row["label"],
                "environment": row["environment"],
                "api_key": decrypt_secret(row["api_key_enc"]),
                "api_secret": decrypt_secret(row["api_secret_enc"]),
                "passphrase": decrypt_secret(row["passphrase_enc"]),
            }
    except Exception:
        pass
    if code == "bitget" and cfg.bitget_api_key and cfg.bitget_api_secret:
        return {
            "exchange_code": "bitget",
            "environment": "demo" if cfg.demo else "live",
            "api_key": cfg.bitget_api_key,
            "api_secret": cfg.bitget_api_secret,
            "passphrase": cfg.bitget_passphrase,
        }
    return None


def get_available_sources() -> dict[str, Any]:
    """Build dynamic list of available data sources from Yahoo Finance + configured/added exchanges."""
    exchanges = []
    credentials = []
    try:
        exchanges = db.list_exchanges() or []
    except Exception as e:
        log.debug(f"list_exchanges skipped: {e}")
    try:
        credentials = db.list_credentials() or []
    except Exception as e:
        log.debug(f"list_credentials skipped: {e}")

    cred_by_code: dict[str, dict] = {}
    active_cred_code: Optional[str] = None
    for cred in credentials:
        code = str(cred.get("exchange_code") or "").lower().strip()
        if not code:
            continue
        if cred.get("is_active"):
            active_cred_code = code
            cred_by_code[code] = cred
        elif code not in cred_by_code:
            cred_by_code[code] = cred

    # Default active CCXT exchange is active credential (if CCXT) else the trade engine's Bitget feed
    active_exchange = active_cred_code or "bitget"

    sources: list[dict] = [
        {
            "id": "auto",
            "name": "All Markets (Auto)",
            "kind": "auto",
            "connected": True,
            "isActive": True,
            "hasCredentials": bool(credentials),
        },
        {
            "id": "yfinance",
            "name": "Global Equities, NSE, ETFs & Crypto",
            "kind": "yfinance",
            "connected": True,
            "isActive": active_exchange == "yfinance_paper",
            "hasCredentials": False,
        },
    ]

    seen: set[str] = {"auto", "yfinance"}
    exchange_rows = list(exchanges)

    # Ensure any exchange that has a saved credential is included even if custom
    known_codes = {str(ex.get("code") or "").lower() for ex in exchange_rows}
    for code, cred in cred_by_code.items():
        if code not in known_codes:
            exchange_rows.append({"code": code, "name": cred.get("label") or code.upper()})

    # Sort: active credential first, then connected credentials, then engine default (bitget), then others
    def _sort_key(ex: dict) -> tuple[int, str]:
        c = str(ex.get("code") or "").lower()
        if c == active_cred_code:
            return (0, c)
        if c in cred_by_code:
            return (1, c)
        if c == "bitget":
            return (2, c)
        return (3, c)

    exchange_rows.sort(key=_sort_key)

    for ex in exchange_rows:
        code = str(ex.get("code") or "").lower().strip()
        if not code or code in seen or code == "yfinance_paper":
            continue
        seen.add(code)
        cred = cred_by_code.get(code)
        is_ccxt = _is_ccxt_exchange(code)
        connected = bool(cred) or (code == "bitget")
        sources.append(
            {
                "id": code,
                "name": ex.get("name") or code.upper(),
                "kind": "ccxt" if is_ccxt else "yfinance_regional",
                "connected": connected,
                "isActive": code == active_exchange,
                "environment": cred.get("environment") if cred else ("paper" if code == "bitget" else None),
                "label": cred.get("label") if cred else None,
                "hasCredentials": bool(cred and cred.get("key_masked") not in ("", "not-set", None)),
            }
        )

    return {
        "sources": sources,
        "activeExchange": active_exchange,
        "connectedExchanges": [s["id"] for s in sources if s["kind"] in ("ccxt", "yfinance_regional") and s["connected"]],
        "watchlistSymbols": _get_engine_watchlist(),
    }


# ── CCXT Dynamic Market Discovery & Historical Daily OHLCV ────────────────────

def _build_ccxt_client(exchange_code: str, use_credentials: bool = True):
    code = exchange_code.lower().strip()
    ex_cls = getattr(ccxt, code, None)
    if ex_cls is None:
        raise ValueError(f"Exchange '{exchange_code}' is not supported by CCXT.")

    params: dict[str, Any] = {
        "enableRateLimit": True,
        "timeout": 15000,
        "options": {"defaultType": "spot"},
    }
    cred = _get_credential_for_exchange(code) if use_credentials else None
    if cred and cred.get("api_key") and cred.get("api_secret"):
        params["apiKey"] = cred["api_key"]
        params["secret"] = cred["api_secret"]
        if cred.get("passphrase"):
            params["password"] = cred["passphrase"]

    client = ex_cls(params)
    if cred and cred.get("environment") == "demo" and cred.get("api_key"):
        try:
            client.set_sandbox_mode(True)
        except Exception:
            pass
    return client


async def fetch_ccxt_tickers(exchange_code: str, refresh: bool = False) -> list[dict]:
    """Fetch live spot markets from any CCXT exchange, sorted dynamically by 24h quote volume."""
    code = exchange_code.lower().strip()
    if not _is_ccxt_exchange(code):
        return []

    cache_key = f"ccxt_tickers:{code}"
    if not refresh:
        cached = _cache_get(cache_key, ttl=180.0)
        if cached is not None:
            return cached

    tickers_raw: dict = {}
    last_err: Optional[Exception] = None
    for use_creds in (True, False):
        client = _build_ccxt_client(code, use_credentials=use_creds)
        try:
            tickers_raw = await client.fetch_tickers()
            break
        except Exception as e:
            last_err = e
            if not use_creds:
                break
        finally:
            try:
                await client.close()
            except Exception:
                pass

    if not tickers_raw:
        if last_err:
            log.warning(f"[{code}] fetch_tickers failed: {last_err}")
        return []

    out: list[dict] = []
    for sym, t in tickers_raw.items():
        if not isinstance(sym, str) or "/" not in sym or ":" in sym:
            continue
        base, quote = sym.split("/", 1)
        if quote not in ("USDT", "USD", "USDC"):
            continue
        last = float(t.get("last") or t.get("close") or 0.0)
        if last <= 0 or not math.isfinite(last):
            continue
        qvol = float(t.get("quoteVolume") or 0.0)
        if qvol <= 0:
            bvol = float(t.get("baseVolume") or 0.0)
            qvol = bvol * last
        if qvol <= 0 or not math.isfinite(qvol):
            continue
        pct = float(t.get("percentage") or 0.0)
        if not math.isfinite(pct):
            pct = 0.0
        # Data-driven detection of dollar-pegged stablecoins (no hardcoded coin list!)
        is_stable = (0.985 <= last <= 1.015) and (abs(pct) < 0.25)
        item = {
            "symbol": sym.upper(),
            "name": base.upper(),
            "market": f"{code.upper()} Spot",
            "exchange": code.upper(),
            "assetClass": "CRYPTO",
            "currency": quote.upper(),
            "price": round(last, 6),
            "changePct": round(pct, 2),
            "volume": round(qvol, 2),
            "source": code,
            "isStablecoin": is_stable,
        }
        _remember_meta(item)
        out.append(item)

    out.sort(key=lambda x: -x["volume"])
    _cache_set(cache_key, out)
    return out


def _period_to_days(period: str) -> int:
    p = (period or "1y").strip().lower()
    m = re.match(r"^(\d+)(d|wk|mo|y)$", p)
    if not m:
        return 365
    val = int(m.group(1))
    unit = m.group(2)
    if unit == "d":
        return max(val, 30)
    if unit == "wk":
        return max(val * 7, 30)
    if unit == "mo":
        return max(val * 31, 35)
    if unit == "y":
        return max(val * 366, 366)
    return 365


def _resolve_symbol_for_exchange(symbol: str, markets: dict) -> Optional[str]:
    """Dynamically map a requested symbol to a valid market on the target CCXT exchange."""
    sym = symbol.strip().upper()
    if sym in markets:
        return sym
    # Handle Yahoo-style crypto tickers like BTC-USD -> BTC/USDT or BTC/USD
    if "-" in sym and "/" not in sym:
        base, quote = sym.split("-", 1)
        if quote == "USD":
            for candidate in (f"{base}/USDT", f"{base}/USD", f"{base}/USDC"):
                if candidate in markets:
                    return candidate
        else:
            candidate = f"{base}/{quote}"
            if candidate in markets:
                return candidate
    # Handle bare base symbol if present on exchange (e.g. BTC -> BTC/USDT)
    if "/" not in sym and "." not in sym and "-" not in sym:
        for candidate in (f"{sym}/USDT", f"{sym}/USD"):
            if candidate in markets:
                return candidate
    return None


async def fetch_ccxt_daily_closes(
    exchange_code: str,
    symbols: list[str],
    period: str,
) -> tuple[dict[str, pd.Series], dict[str, dict]]:
    """Fetch paginated daily closing prices directly from a CCXT exchange."""
    code = exchange_code.lower().strip()
    if not _is_ccxt_exchange(code) or not symbols:
        return {}, {}

    days = _period_to_days(period)
    now_ms = int(time.time() * 1000)
    since_ms = now_ms - int((days + 10) * 86_400 * 1000)

    client = _build_ccxt_client(code, use_credentials=False)
    series_map: dict[str, pd.Series] = {}
    meta_map: dict[str, dict] = {}
    try:
        markets = await client.load_markets()

        async def _fetch_one(orig_sym: str) -> None:
            ex_sym = _resolve_symbol_for_exchange(orig_sym, markets)
            if not ex_sym:
                return
            all_rows: list[list] = []
            cursor = since_ms
            for _ in range(10):
                try:
                    batch = await client.fetch_ohlcv(ex_sym, timeframe="1d", since=cursor, limit=1000)
                except Exception as e:
                    log.debug(f"[{code}] fetch_ohlcv({ex_sym}) failed: {e}")
                    break
                if not batch:
                    break
                all_rows.extend(batch)
                last_ts = int(batch[-1][0])
                next_cursor = last_ts + 86_400_000
                if next_cursor <= cursor or next_cursor >= now_ms or len(batch) < 50:
                    break
                cursor = next_cursor

            if not all_rows:
                return

            df = pd.DataFrame(all_rows, columns=["ts", "open", "high", "low", "close", "volume"])
            df["date"] = pd.to_datetime(df["ts"], unit="ms", utc=True).dt.tz_localize(None).dt.normalize()
            df["close"] = pd.to_numeric(df["close"], errors="coerce")
            df = df.dropna(subset=["close"]).drop_duplicates(subset=["date"], keep="last").sort_values("date")
            if df.empty:
                return

            s = pd.Series(df["close"].values, index=df["date"], name=orig_sym)
            series_map[orig_sym] = s
            mkt = markets.get(ex_sym, {})
            base = str(mkt.get("base") or ex_sym.split("/")[0]).upper()
            quote = str(mkt.get("quote") or (ex_sym.split("/")[1] if "/" in ex_sym else "USDT")).upper()
            meta = {
                "symbol": orig_sym,
                "exchangeSymbol": ex_sym,
                "name": base,
                "market": f"{code.upper()} Spot",
                "exchange": code.upper(),
                "assetClass": "CRYPTO",
                "currency": quote,
                "source": code,
            }
            _remember_meta(meta)
            meta_map[orig_sym] = meta

        await asyncio.gather(*(_fetch_one(s) for s in symbols), return_exceptions=True)
    except Exception as e:
        log.warning(f"[{code}] load_markets / history failed: {e}")
    finally:
        try:
            await client.close()
        except Exception:
            pass

    return series_map, meta_map


# ── Yahoo Finance Dynamic Screeners, Search, Metadata, Rates & Benchmarks ────

def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except Exception:
        return default


_EXCHANGE_DISPLAY: dict[str, str] = {
    "NSI": "NSE",
    "BSE": "BSE",
    "NMS": "NASDAQ",
    "NGM": "NASDAQ",
    "NCM": "NASDAQ",
    "NYQ": "NYSE",
    "PCX": "NYSE Arca",
    "ASE": "AMEX",
    "CCC": "Crypto",
    "LSE": "LSE",
    "TOR": "TSX",
    "HKG": "HKEX",
    "TYO": "TSE",
}


def _normalize_yf_quote(q: dict, default_asset_class: str = "EQUITY") -> Optional[dict]:
    sym = str(q.get("symbol") or "").strip().upper()
    if not sym:
        return None
    name = str(q.get("shortName") or q.get("shortname") or q.get("longName") or q.get("longname") or sym).strip()
    raw_exch = str(q.get("exchange") or "").upper().strip()
    exch = _EXCHANGE_DISPLAY.get(raw_exch) or str(q.get("exchDisp") or q.get("fullExchangeName") or raw_exch or "Global").strip()
    qtype = str(q.get("quoteType") or default_asset_class).upper().strip()
    currency = str(q.get("currency") or "").upper().strip()
    price = _safe_float(q.get("regularMarketPrice") or q.get("fulldayPrice"), 0.0)
    pct = _safe_float(q.get("regularMarketChangePercent") or q.get("regularMarketPercentChange") or q.get("fulldayChangePercent"), 0.0)
    vol = _safe_float(q.get("regularMarketVolume") or q.get("averageDailyVolume3Month"), 0.0)
    mcap = _safe_float(q.get("marketCap"), 0.0)
    sector = str(q.get("sectorDisp") or q.get("sector") or q.get("industryName") or "").strip()

    item = {
        "symbol": sym,
        "name": name,
        "market": exch,
        "exchange": str(q.get("exchange") or exch),
        "assetClass": qtype,
        "sector": sector,
        "currency": currency,
        "price": round(price, 4) if price > 0 else None,
        "changePct": round(pct, 2) if price > 0 else None,
        "volume": round(vol, 2) if vol > 0 else None,
        "marketCap": round(mcap, 2) if mcap > 0 else None,
        "source": "yfinance",
    }
    _remember_meta(item)
    return item


def _yf_screen_sync(
    query: Any,
    count: int = 8,
    sort_field: Optional[str] = None,
    sort_asc: bool = False,
) -> list[dict]:
    import yfinance as yf

    kwargs: dict[str, Any] = {}
    if isinstance(query, str):
        kwargs["count"] = count
    else:
        kwargs["size"] = count
        if sort_field:
            kwargs["sortField"] = sort_field
            kwargs["sortAsc"] = sort_asc

    resp = yf.screen(query, **kwargs)
    quotes = resp.get("quotes", []) if isinstance(resp, dict) else []
    items: list[dict] = []
    for q in quotes:
        norm = _normalize_yf_quote(q)
        if norm:
            items.append(norm)
    return items


def _yf_nse_leaders_sync(count: int = 8) -> list[dict]:
    from yfinance import EquityQuery

    q = EquityQuery("and", [EquityQuery("eq", ["region", "in"]), EquityQuery("eq", ["exchange", "NSI"])])
    return _yf_screen_sync(q, count=count, sort_field="intradaymarketcap", sort_asc=False)


def _yf_crypto_leaders_sync(count: int = 8) -> list[dict]:
    import yfinance as yf

    df = yf.Lookup("-USD").get_cryptocurrency(count=count)
    if df is None or df.empty:
        return []
    items: list[dict] = []
    for sym, row in df.iterrows():
        q = row.to_dict()
        q["symbol"] = str(sym)
        q["currency"] = "USD"
        q["quoteType"] = "CRYPTOCURRENCY"
        norm = _normalize_yf_quote(q, default_asset_class="CRYPTOCURRENCY")
        if norm:
            items.append(norm)
    return items


def _yf_search_sync(query: str, limit: int = 15, prefer_india: bool = False) -> list[dict]:
    import yfinance as yf

    q = (query or "").strip()
    if not q:
        return []

    by_sym: dict[str, dict] = {}

    # 1. Lookup gives live price, % change, exchange, quoteType
    try:
        df = yf.Lookup(q).get_all(count=limit)
        if df is not None and not df.empty:
            for sym, row in df.iterrows():
                rec = row.to_dict()
                rec["symbol"] = str(sym)
                norm = _normalize_yf_quote(rec)
                if norm:
                    by_sym[norm["symbol"]] = norm
    except Exception as e:
        log.debug(f"yf.Lookup('{q}') skipped: {e}")

    # 2. Search adds broader fuzzy matching + sector/exchDisp
    try:
        s = yf.Search(q, max_results=limit, news_count=0)
        for quote in getattr(s, "quotes", []) or []:
            norm = _normalize_yf_quote(quote)
            if not norm:
                continue
            sym = norm["symbol"]
            if sym in by_sym:
                # Merge missing fields without losing live price
                existing = by_sym[sym]
                for k in ("name", "market", "sector", "currency", "assetClass"):
                    if not existing.get(k) and norm.get(k):
                        existing[k] = norm[k]
            else:
                by_sym[sym] = norm
    except Exception as e:
        log.debug(f"yf.Search('{q}') skipped: {e}")

    results = list(by_sym.values())
    if prefer_india:
        results.sort(
            key=lambda x: (
                0 if (x["symbol"].endswith(".NS") or x["symbol"].endswith(".BO") or x.get("exchange") in ("NSI", "BSE")) else 1
            )
        )
    return results[:limit]


def _yf_live_risk_free_rate_sync() -> tuple[float, str]:
    """Fetch live Treasury yield dynamically from Yahoo Finance Market summary (no hardcoded tickers)."""
    cached = _cache_get("yf_risk_free", ttl=3600.0)
    if cached is not None:
        return cached

    import yfinance as yf

    for region in ("US", "RATES"):
        try:
            summary = yf.Market(region).summary or {}
            candidates = []
            for _exch, entry in summary.items():
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("shortName") or "").lower()
                sym = str(entry.get("symbol") or "")
                price = _safe_float(entry.get("regularMarketPrice"), 0.0)
                if price <= 0 or price >= 25:
                    continue
                if any(k in name for k in ("bond", "bill", "treasury", "yield")) and sym.startswith("^"):
                    # Prefer 13-week or 10-year yield over 30-year
                    prio = 0 if "13" in name or "bill" in name else 1 if "10" in name else 2
                    candidates.append((prio, price, sym, entry.get("shortName") or sym))
            if candidates:
                candidates.sort(key=lambda x: x[0])
                _, yield_pct, sym, label = candidates[0]
                res = (round(yield_pct / 100.0, 5), f"Live Treasury ({label} {sym})")
                return _cache_set("yf_risk_free", res)
        except Exception as e:
            log.debug(f"yf.Market('{region}') risk-free probe failed: {e}")

    return (0.0, "Live rate unavailable (0.0%)")


def _yf_resolve_benchmark_sync(asset_metas: list[dict]) -> Optional[tuple[str, str]]:
    """Dynamically look up a matching live market index from Yahoo Finance (no hardcoded symbols)."""
    if not asset_metas:
        return None

    asset_classes = {str(m.get("assetClass") or "").upper() for m in asset_metas}
    currencies = [str(m.get("currency") or "").upper() for m in asset_metas if m.get("currency")]
    exchanges = {str(m.get("exchange") or "").upper() for m in asset_metas}
    dominant_ccy = max(set(currencies), key=currencies.count) if currencies else ""

    if asset_classes and asset_classes.issubset({"CRYPTOCURRENCY", "CRYPTO"}):
        cache_key = "yf_bench:crypto"
        cached = _cache_get(cache_key, ttl=900.0)
        if cached is not None:
            return cached
        try:
            import yfinance as yf
            df = yf.Lookup("-USD").get_cryptocurrency(count=1)
            if df is not None and not df.empty:
                sym = str(df.index[0])
                name = str(df.iloc[0].get("shortName") or sym)
                return _cache_set(cache_key, (sym, name))
        except Exception:
            return None

    # Regional equity index lookup by live currency / exchange metadata
    if dominant_ccy == "INR" or exchanges.intersection({"NSI", "BSE", "NSE"}):
        query_name = "NIFTY 50"
    elif dominant_ccy == "GBP" or "LSE" in exchanges:
        query_name = "FTSE 100"
    elif dominant_ccy == "EUR":
        query_name = "EURO STOXX 50"
    elif dominant_ccy == "JPY":
        query_name = "Nikkei 225"
    elif dominant_ccy == "HKD":
        query_name = "Hang Seng"
    else:
        query_name = "S&P 500"

    cache_key = f"yf_bench:{query_name}"
    cached = _cache_get(cache_key, ttl=900.0)
    if cached is not None:
        return cached

    try:
        import yfinance as yf
        df = yf.Lookup(query_name).get_index(count=1)
        if df is not None and not df.empty:
            sym = str(df.index[0])
            name = str(df.iloc[0].get("shortName") or query_name)
            return _cache_set(cache_key, (sym, name))
    except Exception as e:
        log.debug(f"Benchmark lookup '{query_name}' failed: {e}")
    return None


def _yf_fetch_metadata_sync(symbols: list[str]) -> dict[str, dict]:
    """Enrich Yahoo Finance symbols with live currency, exchange, quoteType, and name."""
    import yfinance as yf

    out: dict[str, dict] = {}
    for sym in symbols:
        cached = _get_cached_meta(sym)
        if cached and cached.get("currency") and cached.get("assetClass"):
            out[sym] = cached
            continue
        meta = dict(cached) if cached else {"symbol": sym, "source": "yfinance"}
        try:
            tk = yf.Ticker(sym)
            fi = tk.fast_info
            ccy = getattr(fi, "currency", None)
            exch = getattr(fi, "exchange", None)
            qtype = getattr(fi, "quote_type", None)
            if ccy:
                meta["currency"] = str(ccy).upper()
            if exch:
                meta["exchange"] = str(exch).upper()
                meta.setdefault("market", str(exch).upper())
            if qtype:
                meta["assetClass"] = str(qtype).upper()
        except Exception as e:
            log.debug(f"fast_info failed for {sym}: {e}")
        meta.setdefault("name", sym)
        meta.setdefault("source", "yfinance")
        _remember_meta(meta)
        out[sym] = meta
    return out


def normalize_for_yfinance(sym: str) -> str:
    """Convert an exchange crypto pair (BASE/USDT) dynamically to Yahoo Finance format (BASE-USD)."""
    s = sym.strip().upper()
    if "/" in s:
        base, quote = s.split("/", 1)
        yf_quote = "USD" if quote in ("USDT", "USDC", "BUSD", "FDUSD", "USDE") else quote
        return f"{base}-{yf_quote}"
    return s


def _yf_download_closes_sync(tickers: list[str], period: str) -> pd.DataFrame:
    import yfinance as yf

    if not tickers:
        return pd.DataFrame()
    raw = yf.download(
        tickers,
        period=period,
        interval="1d",
        progress=False,
        auto_adjust=True,
        group_by="column",
    )
    if raw is None or raw.empty:
        return pd.DataFrame()

    if isinstance(raw.columns, pd.MultiIndex):
        closes = raw["Close"] if "Close" in raw.columns.get_level_values(0) else raw.xs(raw.columns.levels[0][0], axis=1)
    else:
        closes = raw[["Close"]].rename(columns={"Close": tickers[0]})

    if isinstance(closes, pd.Series):
        closes = closes.to_frame(name=tickers[0])

    idx = pd.to_datetime(closes.index)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_convert("UTC").tz_localize(None)
    closes = closes.copy()
    closes.index = idx.normalize()
    closes = closes[~closes.index.duplicated(keep="last")].sort_index()
    closes = closes.dropna(axis=1, how="all")
    return closes


# ── Public Async Discovery, Search & Multi-Source History API ─────────────────

async def get_live_risk_free_rate() -> tuple[float, str]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _yf_live_risk_free_rate_sync)


async def discover_universe(source: str = "auto", refresh: bool = False) -> dict[str, Any]:
    """Dynamically discover live presets, tickers, sources, and live risk-free rate.

    All baskets and tickers come live from Yahoo Finance screeners/lookups,
    connected CCXT exchanges, and the active trading watchlist.
    """
    src = (source or "auto").strip().lower()
    cache_key = f"universe:{src}"
    if not refresh:
        cached = _cache_get(cache_key, ttl=240.0)
        if cached is not None:
            # Always keep watchlist & sources fresh in case user added a connection/symbol
            live_meta = get_available_sources()
            return {
                **cached,
                "sources": live_meta["sources"],
                "activeExchange": live_meta["activeExchange"],
                "watchlistSymbols": live_meta["watchlistSymbols"],
                "defaultCapital": _get_portfolio_capital(),
            }

    loop = asyncio.get_running_loop()
    source_meta = get_available_sources()
    watchlist = source_meta["watchlistSymbols"]
    connected_exchanges = source_meta["connectedExchanges"]
    active_exchange = source_meta["activeExchange"]

    presets: dict[str, dict] = {}
    all_tickers: list[dict] = []
    warnings: list[str] = []

    # Decide which CCXT exchanges and Yahoo screeners to query for this source filter
    ccxt_targets: list[str] = []
    include_yf_global = src in ("auto", "yfinance", "yfinance_paper")
    include_yf_india = src in ("auto", "yfinance", "yfinance_paper", "zerodha")

    if _is_ccxt_exchange(src):
        ccxt_targets = [src]
    elif src == "auto":
        for ex_code in connected_exchanges:
            if _is_ccxt_exchange(ex_code) and ex_code not in ccxt_targets:
                ccxt_targets.append(ex_code)
        if not ccxt_targets:
            ccxt_targets = ["bitget"]

    # Build concurrent tasks
    task_specs: list[tuple[str, Any]] = []
    for ex_code in ccxt_targets[:3]:
        task_specs.append((f"ccxt:{ex_code}", fetch_ccxt_tickers(ex_code, refresh=refresh)))

    if include_yf_india:
        task_specs.append(("yf:nse", loop.run_in_executor(None, lambda: _yf_nse_leaders_sync(8))))
    if include_yf_global:
        task_specs.append(("yf:us_active", loop.run_in_executor(None, lambda: _yf_screen_sync("most_actives", 8))))
        task_specs.append(("yf:us_tech", loop.run_in_executor(None, lambda: _yf_screen_sync("growth_technology_stocks", 8))))
        task_specs.append(("yf:us_etfs", loop.run_in_executor(None, lambda: _yf_screen_sync("top_etfs_us", 8))))
        task_specs.append(("yf:crypto", loop.run_in_executor(None, lambda: _yf_crypto_leaders_sync(8))))

    task_specs.append(("yf:rf", get_live_risk_free_rate()))

    results_raw = await asyncio.gather(*(coro for _, coro in task_specs), return_exceptions=True)
    fetched: dict[str, Any] = {}
    for (label, _), res in zip(task_specs, results_raw):
        if isinstance(res, Exception):
            warnings.append(f"{label}: {res}")
            log.warning(f"discover_universe {label} failed: {res}")
        else:
            fetched[label] = res

    # 1. Active Watchlist basket (user's live added symbols in Trade Engine)
    if len(watchlist) >= 2 and (src == "auto" or src == active_exchange or _is_ccxt_exchange(src)):
        wl_source = active_exchange if _is_ccxt_exchange(active_exchange) else "yfinance"
        presets["active_watchlist"] = {
            "name": f"My Watchlist ({wl_source.upper()})",
            "assetClass": "watchlist",
            "source": wl_source,
            "currency": "USD",
            "symbols": watchlist[:12],
            "dynamic": True,
        }

    # 2. Connected / Added Exchange Top Liquid Baskets
    ex_name_map = {s["id"]: s["name"] for s in source_meta["sources"]}
    for ex_code in ccxt_targets[:3]:
        items = fetched.get(f"ccxt:{ex_code}") or []
        if not items:
            continue
        non_stable = [it for it in items if not it.get("isStablecoin")]
        top_basket = (non_stable if len(non_stable) >= 2 else items)[:6]
        if len(top_basket) >= 2:
            presets[f"exchange_{ex_code}"] = {
                "name": f"{ex_name_map.get(ex_code, ex_code.upper())} Top Volume",
                "assetClass": "crypto",
                "source": ex_code,
                "currency": top_basket[0].get("currency", "USDT"),
                "symbols": [it["symbol"] for it in top_basket],
                "dynamic": True,
            }
        all_tickers.extend(non_stable[:12])

    # 3. Live Global Screener Baskets
    yf_baskets = [
        ("yf:nse", "yf_nse_leaders", "NSE India Leaders", "equity_in", "INR"),
        ("yf:us_active", "yf_us_actives", "US Most Active", "equity_us", "USD"),
        ("yf:us_tech", "yf_us_tech", "US Tech Growth", "equity_us", "USD"),
        ("yf:us_etfs", "yf_top_etfs", "Top US ETFs", "etf", "USD"),
        ("yf:crypto", "yf_crypto_leaders", "Top Cryptocurrencies", "crypto", "USD"),
    ]
    for fetch_key, preset_key, label, asset_class, fallback_ccy in yf_baskets:
        items = fetched.get(fetch_key) or []
        if len(items) >= 2:
            top = items[:6]
            ccy = next((it.get("currency") for it in top if it.get("currency")), fallback_ccy)
            presets[preset_key] = {
                "name": label,
                "assetClass": asset_class,
                "source": "yfinance",
                "currency": ccy,
                "symbols": [it["symbol"] for it in top],
                "dynamic": True,
            }
        all_tickers.extend(items[:8])

    # Deduplicate live ticker catalog while preserving discovery order
    deduped_tickers: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()
    for it in all_tickers:
        k = (it["symbol"], it.get("source", ""))
        if k in seen_keys:
            continue
        seen_keys.add(k)
        deduped_tickers.append(
            {
                "symbol": it["symbol"],
                "name": it.get("name", it["symbol"]),
                "market": it.get("market", ""),
                "sector": it.get("sector", ""),
                "assetClass": it.get("assetClass", ""),
                "currency": it.get("currency", ""),
                "price": it.get("price"),
                "changePct": it.get("changePct"),
                "volume": it.get("volume"),
                "source": it.get("source", "yfinance"),
            }
        )

    rf_rate, rf_source = fetched.get("yf:rf", (0.0, "Live rate unavailable (0.0%)"))

    payload = {
        "presets": presets,
        "tickers": deduped_tickers,
        "sources": source_meta["sources"],
        "activeExchange": active_exchange,
        "watchlistSymbols": watchlist,
        "riskFreeRate": rf_rate,
        "riskFreeSource": rf_source,
        "defaultCapital": _get_portfolio_capital(),
        "warnings": warnings,
        "fetchedAt": int(time.time() * 1000),
    }
    if presets or deduped_tickers:
        _cache_set(cache_key, payload)
    return payload


async def search_symbols(
    query: str,
    source: str = "auto",
    limit: int = 20,
) -> dict[str, Any]:
    """Live symbol search across Yahoo Finance and/or connected/added CCXT exchanges."""
    q = (query or "").strip()
    src = (source or "auto").strip().lower()
    lim = max(1, min(int(limit or 20), 50))

    source_meta = get_available_sources()
    connected_exchanges = source_meta["connectedExchanges"]
    loop = asyncio.get_running_loop()

    # Empty query -> return top live discovered tickers for the selected source
    if not q:
        uni = await discover_universe(source=src, refresh=False)
        return {
            "ok": True,
            "query": "",
            "source": src,
            "results": uni.get("tickers", [])[:lim],
        }

    cache_key = f"search:{src}:{q.lower()}:{lim}"
    cached = _cache_get(cache_key, ttl=120.0)
    if cached is not None:
        return cached

    q_lower = q.lower()
    tasks: list[tuple[str, Any]] = []

    if src in ("auto", "yfinance", "yfinance_paper", "zerodha"):
        prefer_in = src == "zerodha"
        tasks.append(("yfinance", loop.run_in_executor(None, lambda: _yf_search_sync(q, limit=lim, prefer_india=prefer_in))))

    ccxt_targets: list[str] = []
    if _is_ccxt_exchange(src):
        ccxt_targets = [src]
    elif src == "auto":
        for ex_code in connected_exchanges:
            if _is_ccxt_exchange(ex_code) and ex_code not in ccxt_targets:
                ccxt_targets.append(ex_code)
        if not ccxt_targets:
            ccxt_targets = ["bitget"]

    for ex_code in ccxt_targets[:3]:
        tasks.append((ex_code, fetch_ccxt_tickers(ex_code, refresh=False)))

    raw_results = await asyncio.gather(*(coro for _, coro in tasks), return_exceptions=True)

    combined: list[dict] = []
    seen: set[tuple[str, str]] = set()
    warnings: list[str] = []

    for (label, _), res in zip(tasks, raw_results):
        if isinstance(res, Exception):
            warnings.append(f"{label}: {res}")
            continue
        if label == "yfinance":
            for it in res or []:
                k = (it["symbol"], "yfinance")
                if k not in seen:
                    seen.add(k)
                    combined.append(it)
        else:
            matches = [
                it
                for it in (res or [])
                if q_lower in it["symbol"].lower() or q_lower in it["name"].lower()
            ]
            # Exact base/symbol matches first, then highest live 24h volume
            matches.sort(
                key=lambda x: (
                    0 if x["name"].lower() == q_lower or x["symbol"].lower() == q_lower else 1,
                    -(x.get("volume") or 0.0),
                )
            )
            for it in matches[:lim]:
                k = (it["symbol"], label)
                if k not in seen:
                    seen.add(k)
                    combined.append(it)

    result = {
        "ok": True,
        "query": q,
        "source": src,
        "results": combined[:lim],
        "warnings": warnings,
    }
    if combined:
        _cache_set(cache_key, result)
    return result


async def fetch_aligned_closes(
    symbols: list[str],
    period: str = "1y",
    source: str = "auto",
    benchmark: Optional[str] = None,
) -> dict[str, Any]:
    """Download and align daily close series from Yahoo Finance and/or connected exchanges.

    Routing rules:
      - source == 'yfinance' / 'yfinance_paper' / 'zerodha': fetch all from Yahoo Finance.
      - source == <ccxt exchange> (e.g. 'bitget', 'binance', 'bybit'): fetch from that
        exchange first, automatically falling back to Yahoo Finance for equities/ETFs or
        symbols without sufficient exchange daily history.
      - source == 'auto': fetch exchange pairs ('BASE/QUOTE') from the active connected
        CCXT exchange (fallback Yahoo Finance), and all other tickers from Yahoo Finance.
    """
    src = (source or "auto").strip().lower()
    loop = asyncio.get_running_loop()
    source_meta = get_available_sources()
    active_ccxt = source_meta["activeExchange"] if _is_ccxt_exchange(source_meta["activeExchange"]) else "bitget"

    series_by_sym: dict[str, pd.Series] = {}
    source_by_sym: dict[str, str] = {}
    meta_by_sym: dict[str, dict] = {}

    ccxt_exchange: Optional[str] = None
    ccxt_candidates: list[str] = []
    yf_candidates: list[str] = []

    if _is_ccxt_exchange(src):
        ccxt_exchange = src
        ccxt_candidates = list(symbols)
    elif src == "auto":
        ccxt_exchange = active_ccxt
        for s in symbols:
            if "/" in s:
                ccxt_candidates.append(s)
            else:
                yf_candidates.append(s)
    else:
        yf_candidates = list(symbols)

    # 1. Fetch from CCXT exchange first for exchange candidates
    if ccxt_exchange and ccxt_candidates:
        ccxt_series, ccxt_metas = await fetch_ccxt_daily_closes(ccxt_exchange, ccxt_candidates, period)
        for sym in ccxt_candidates:
            s = ccxt_series.get(sym)
            if s is not None and len(s) >= 20:
                series_by_sym[sym] = s
                source_by_sym[sym] = ccxt_exchange
                if sym in ccxt_metas:
                    meta_by_sym[sym] = ccxt_metas[sym]
            else:
                # Fallback to Yahoo Finance if exchange lacks >=20 daily bars
                yf_candidates.append(sym)

    # 2. Fetch remaining candidates from Yahoo Finance
    if yf_candidates:
        yf_map = {sym: normalize_for_yfinance(sym) for sym in yf_candidates}
        unique_yf = list(dict.fromkeys(yf_map.values()))
        yf_df = await loop.run_in_executor(None, lambda: _yf_download_closes_sync(unique_yf, period))
        yf_metas = await loop.run_in_executor(None, lambda: _yf_fetch_metadata_sync(unique_yf))
        for orig_sym, yf_sym in yf_map.items():
            if not yf_df.empty and yf_sym in yf_df.columns:
                col = yf_df[yf_sym].dropna()
                if len(col) >= 20:
                    series_by_sym[orig_sym] = col.rename(orig_sym)
                    source_by_sym[orig_sym] = "yfinance"
                    m = dict(yf_metas.get(yf_sym, {"symbol": orig_sym, "name": orig_sym, "source": "yfinance"}))
                    m["symbol"] = orig_sym
                    m["yfSymbol"] = yf_sym
                    meta_by_sym[orig_sym] = m

    # 3. Resolve benchmark dynamically if not explicitly disabled ("none")
    bench_symbol: Optional[str] = None
    bench_name: Optional[str] = None
    bench_series: Optional[pd.Series] = None
    bench_source: Optional[str] = None

    bench_req = (benchmark or "").strip()
    if bench_req.lower() != "none" and series_by_sym:
        if bench_req:
            bench_symbol = bench_req.upper()
            bench_name = bench_symbol
        else:
            used_sources = set(source_by_sym.values())
            if len(used_sources) == 1 and next(iter(used_sources)) != "yfinance":
                # Pure CCXT exchange basket -> pick live #1 non-stablecoin pair from that exchange
                ex_code = next(iter(used_sources))
                ex_tickers = await fetch_ccxt_tickers(ex_code, refresh=False)
                top_bench = next((t for t in ex_tickers if not t.get("isStablecoin")), None)
                if top_bench:
                    bench_symbol = top_bench["symbol"]
                    bench_name = f"{top_bench['name']} ({ex_code.upper()})"
            else:
                # Resolve matching regional/asset-class index dynamically from Yahoo Finance
                metas = list(meta_by_sym.values())
                resolved = await loop.run_in_executor(None, lambda: _yf_resolve_benchmark_sync(metas))
                if resolved:
                    bench_symbol, bench_name = resolved

        if bench_symbol:
            if bench_symbol in series_by_sym:
                bench_series = series_by_sym[bench_symbol]
                bench_source = source_by_sym.get(bench_symbol)
            else:
                # Try exchange first if '/' pair, else Yahoo Finance
                if "/" in bench_symbol and ccxt_exchange:
                    b_ser_map, _ = await fetch_ccxt_daily_closes(ccxt_exchange, [bench_symbol], period)
                    if bench_symbol in b_ser_map:
                        bench_series = b_ser_map[bench_symbol]
                        bench_source = ccxt_exchange
                if bench_series is None:
                    b_yf = normalize_for_yfinance(bench_symbol)
                    b_df = await loop.run_in_executor(None, lambda: _yf_download_closes_sync([b_yf], period))
                    if not b_df.empty and b_yf in b_df.columns:
                        bench_series = b_df[b_yf].dropna()
                        bench_source = "yfinance"

    # 4. Align all asset series into one clean DataFrame
    if not series_by_sym:
        return {
            "closes": pd.DataFrame(),
            "benchmarkSeries": None,
            "benchmarkSymbol": bench_symbol,
            "benchmarkName": bench_name,
            "benchmarkSource": bench_source,
            "symbolSources": source_by_sym,
            "symbolMeta": meta_by_sym,
        }

    closes = pd.concat(series_by_sym, axis=1)
    closes = closes.sort_index().ffill().dropna()

    return {
        "closes": closes,
        "benchmarkSeries": bench_series,
        "benchmarkSymbol": bench_symbol if bench_series is not None else None,
        "benchmarkName": bench_name if bench_series is not None else None,
        "benchmarkSource": bench_source if bench_series is not None else None,
        "symbolSources": source_by_sym,
        "symbolMeta": meta_by_sym,
    }
