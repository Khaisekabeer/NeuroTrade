"""Bitget exchange client built on ccxt.

Handles:
  - live market data via Bitget public REST API (no keys required!) with Yahoo Finance fallback
  - signed authenticated requests (balance, place order, cancel, positions) when keys are set
  - paper-trading execution shim when PAPER_MODE=true
  - rolling API call log for the dashboard API Monitor panel
"""
from __future__ import annotations
import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timezone
from typing import Optional

import ccxt.async_support as ccxt
import pandas as pd

from shared.config import cfg
from shared.timeseries_store import ts_store

log = logging.getLogger("bitget")

# ── Yahoo Finance symbol mapping ──────────────────────────────────────────────
_YF_MAP: dict[str, str] = {
    "BTC/USDT": "BTC-USD",
    "ETH/USDT": "ETH-USD",
    "SOL/USDT": "SOL-USD",
    "BNB/USDT": "BNB-USD",
    "XRP/USDT": "XRP-USD",
    "ADA/USDT": "ADA-USD",
    "DOGE/USDT": "DOGE-USD",
    "AVAX/USDT": "AVAX-USD",
    "LINK/USDT": "LINK-USD",
    "DOT/USDT": "DOT-USD",
    "MATIC/USDT": "MATIC-USD",
    "LTC/USDT": "LTC-USD",
}


def _to_yf_ticker(symbol: str) -> str:
    """Convert CCXT symbol (BTC/USDT) to Yahoo Finance ticker (BTC-USD)."""
    if symbol in _YF_MAP:
        return _YF_MAP[symbol]
    base = symbol.split("/")[0]
    return f"{base}-USD"


class BitgetClient:
    def __init__(self, paper: Optional[bool] = None):
        self.paper = paper if paper is not None else cfg.paper
        self._has_keys: bool = bool(
            cfg.bitget_api_key and cfg.bitget_api_secret and cfg.bitget_passphrase
        )
        self.ex = ccxt.bitget(
            {
                "apiKey": cfg.bitget_api_key,
                "secret": cfg.bitget_api_secret,
                "password": cfg.bitget_passphrase,
                "enableRateLimit": True,
                "options": {"defaultType": "spot"},
            }
        )
        if cfg.demo and self._has_keys:
            self.ex.set_sandbox_mode(True)

        if not self._has_keys:
            log.info(
                "Bitget API keys not configured — using Bitget public REST API (with Yahoo Finance fallback). "
                "Paper trading is active."
            )

        # paper-trading state
        self._cash: float = cfg.starting_capital
        self._positions: dict[str, dict] = {}
        self._yf_cache: dict[str, dict] = {}

        # Short-lived caches to prevent redundant REST bursts from concurrent dashboard polls
        self._ticker_cache: dict[str, tuple[float, dict]] = {}
        self._ohlcv_cache: dict[tuple[str, str, int], tuple[float, pd.DataFrame]] = {}
        self._data_source: str = "bitget"

        # Rolling API log for /api/debug (ApiMonitor panel)
        self.api_log: deque[dict] = deque(maxlen=100)

        # Connectivity health telemetry for the fail-closed Connectivity Guard
        self.consecutive_errors: int = 0
        self.last_success_ts: float = time.time()
        self.last_error: str = ""

    def _record_api(
        self,
        method: str,
        endpoint: str,
        product: str,
        kind: str,
        request: dict | None,
        response: object,
        ok: bool,
        start_t: float,
    ):
        self.api_log.appendleft(
            {
                "ts": int(time.time() * 1000),
                "method": method,
                "endpoint": endpoint,
                "product": product,
                "kind": kind,
                "request": request,
                "response": response,
                "ok": ok,
                "durationMs": int((time.perf_counter() - start_t) * 1000),
            }
        )

    # ── Market Data ──────────────────────────────────────────────────────────

    async def fetch_ohlcv(
        self, symbol: str, timeframe: str = None, limit: int = 300
    ) -> pd.DataFrame:
        """Fetch OHLCV candles from Bitget public REST API, falling back to Yahoo Finance."""
        tf = timeframe or cfg.timeframe
        cache_key = (symbol, tf, limit)
        cached = self._ohlcv_cache.get(cache_key)
        if cached and (time.time() - cached[0]) < 3.0:
            return cached[1].copy()

        df = await self._fetch_ohlcv_bitget(symbol, tf, limit)
        if not df.empty:
            self.consecutive_errors = 0
            self.last_success_ts = time.time()
            self.last_error = ""
            self._ohlcv_cache[cache_key] = (time.time(), df)
            try:
                ts_store.upsert_df(symbol, tf, df)
            except Exception as e:
                log.debug(f"ts_store upsert skipped: {e}")
        else:
            self.consecutive_errors += 1
            self.last_error = f"Empty OHLCV for {symbol} ({tf})"
        return df

    async def _fetch_ohlcv_bitget(self, symbol: str, tf: str, limit: int) -> pd.DataFrame:
        t0 = time.perf_counter()
        try:
            raw = await self.ex.fetch_ohlcv(symbol, timeframe=tf, limit=limit)
            df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
            df["ts"] = pd.to_datetime(df["ts"], unit="ms")
            self._data_source = "bitget"
            self._record_api(
                "GET",
                f"/api/v2/spot/market/candles?symbol={symbol}&granularity={tf}&limit={limit}",
                "spot",
                "public",
                {"symbol": symbol, "timeframe": tf, "limit": limit},
                {"bars": len(df), "lastClose": float(df["close"].iloc[-1]) if len(df) else None},
                True,
                t0,
            )
            return df
        except Exception as e:
            self._record_api(
                "GET",
                f"/api/v2/spot/market/candles?symbol={symbol}",
                "spot",
                "public",
                {"symbol": symbol, "timeframe": tf, "limit": limit},
                {"error": str(e)},
                False,
                t0,
            )
            log.warning(f"Bitget OHLCV failed for {symbol}, trying yfinance fallback: {e}")
            return await self._fetch_ohlcv_yfinance(symbol, tf, limit)

    async def _fetch_ohlcv_yfinance(self, symbol: str, tf: str, limit: int) -> pd.DataFrame:
        """Fetch OHLCV from Yahoo Finance (free, no auth required)."""
        import yfinance as yf

        yf_sym = _to_yf_ticker(symbol)
        tf_map = {
            "1m": ("1m", "7d"),
            "3m": ("2m", "60d"),
            "5m": ("5m", "60d"),
            "15m": ("15m", "60d"),
            "30m": ("30m", "60d"),
            "1h": ("60m", "730d"),
            "4h": ("1h", "730d"),
            "1d": ("1d", "5y"),
        }
        interval, period = tf_map.get(tf, ("1m", "7d"))

        try:
            loop = asyncio.get_running_loop()
            df_raw = await loop.run_in_executor(
                None,
                lambda: yf.download(
                    yf_sym,
                    period=period,
                    interval=interval,
                    progress=False,
                    auto_adjust=True,
                    prepost=False,
                ),
            )
            if df_raw.empty:
                log.error(f"yfinance returned empty DataFrame for {yf_sym}")
                return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])

            if isinstance(df_raw.columns, pd.MultiIndex):
                df_raw.columns = df_raw.columns.get_level_values(0)

            df = pd.DataFrame()
            df["ts"] = df_raw.index
            df["open"] = df_raw["Open"].values
            df["high"] = df_raw["High"].values
            df["low"] = df_raw["Low"].values
            df["close"] = df_raw["Close"].values
            df["volume"] = df_raw["Volume"].values
            df = df.dropna().tail(limit).reset_index(drop=True)
            self._data_source = "yfinance"
            log.info(f"yfinance {yf_sym}: fetched {len(df)} bars")
            return df
        except Exception as e:
            log.error(f"yfinance fetch failed for {yf_sym}: {e}")
            return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])

    async def fetch_ticker(self, symbol: str) -> dict:
        """Fetch current ticker from Bitget public REST API, falling back to Yahoo Finance."""
        cached = self._ticker_cache.get(symbol)
        if cached and (time.time() - cached[0]) < 2.0:
            return dict(cached[1])

        res = await self._fetch_ticker_bitget(symbol)
        if res.get("last", 0) > 0:
            self.consecutive_errors = 0
            self.last_success_ts = time.time()
            self.last_error = ""
            self._ticker_cache[symbol] = (time.time(), res)
        else:
            self.consecutive_errors += 1
            self.last_error = f"Zero/empty ticker for {symbol}"
        return res

    async def _fetch_ticker_bitget(self, symbol: str) -> dict:
        t0 = time.perf_counter()
        try:
            t = await self.ex.fetch_ticker(symbol)
            last = float(t.get("last") or t.get("close") or 0.0)
            open_px = float(t.get("open") or last or 0.0)
            pct = t.get("percentage")
            if pct is None and open_px > 0:
                pct = ((last - open_px) / open_px) * 100.0
            result = {
                "symbol": symbol,
                "last": last,
                "bid": float(t.get("bid") or last * 0.9999),
                "ask": float(t.get("ask") or last * 1.0001),
                "percentage": float(pct or 0.0),
                "quoteVolume24h": float(t.get("quoteVolume") or 0.0),
                "timestamp": int(t.get("timestamp") or int(datetime.now(timezone.utc).timestamp() * 1000)),
                "open": open_px,
                "high": float(t.get("high") or last),
                "low": float(t.get("low") or last),
            }
            self._data_source = "bitget"
            self._record_api(
                "GET",
                f"/api/v2/spot/market/tickers?symbol={symbol}",
                "spot",
                "public",
                {"symbol": symbol},
                {"last": result["last"], "change24h": round(result["percentage"], 2)},
                True,
                t0,
            )
            return result
        except Exception as e:
            self._record_api(
                "GET",
                f"/api/v2/spot/market/tickers?symbol={symbol}",
                "spot",
                "public",
                {"symbol": symbol},
                {"error": str(e)},
                False,
                t0,
            )
            log.warning(f"Bitget ticker failed for {symbol}, trying yfinance: {e}")
            return await self._fetch_ticker_yfinance(symbol)

    async def _fetch_ticker_yfinance(self, symbol: str) -> dict:
        """Get latest price from Yahoo Finance."""
        import yfinance as yf

        yf_sym = _to_yf_ticker(symbol)
        try:
            loop = asyncio.get_running_loop()
            ticker = await loop.run_in_executor(None, lambda: yf.Ticker(yf_sym))
            info = await loop.run_in_executor(None, lambda: ticker.fast_info)
            price = float(getattr(info, "last_price", 0) or 0)
            prev_close = float(getattr(info, "previous_close", price) or price)
            change_pct = ((price - prev_close) / prev_close * 100) if prev_close else 0

            result = {
                "symbol": symbol,
                "last": price,
                "bid": price * 0.9998,
                "ask": price * 1.0002,
                "percentage": change_pct,
                "quoteVolume24h": float(getattr(info, "three_month_average_volume", 0) or 0),
                "timestamp": int(datetime.now(timezone.utc).timestamp() * 1000),
                "open": prev_close,
                "high": float(getattr(info, "year_high", price) or price),
                "low": float(getattr(info, "year_low", price) or price),
            }
            self._yf_cache[symbol] = {"price": price, "ts": result["timestamp"]}
            self._data_source = "yfinance"
            return result
        except Exception as e:
            log.error(f"yfinance ticker failed for {yf_sym}: {e}")
            cached = self._yf_cache.get(symbol, {})
            return {
                "symbol": symbol,
                "last": cached.get("price", 0.0),
                "bid": 0.0,
                "ask": 0.0,
                "percentage": 0.0,
                "quoteVolume24h": 0.0,
                "timestamp": int(datetime.now(timezone.utc).timestamp() * 1000),
            }

    async def fetch_balance(self) -> dict:
        """Fetch account balance. Returns paper balance when in paper mode."""
        if self.paper or not self._has_keys:
            return {"USDT": {"free": self._cash, "used": 0.0, "total": self._cash}}
        bal = await self.ex.fetch_balance()
        return bal.get("total", {})

    async def fetch_positions(self) -> list:
        """Fetch open positions. Returns paper positions when in paper mode."""
        if self.paper or not self._has_keys:
            return list(self._positions.values())
        try:
            return await self.ex.fetch_positions()
        except Exception as e:
            log.warning(f"fetch_positions failed: {e}")
            return []

    async def fetch_order_book(self, symbol: str, limit: int = 10) -> dict:
        """Fetch live order-book depth & spread (falls back to ticker bid/ask if unavailable)."""
        t0 = time.perf_counter()
        try:
            ob = await self.ex.fetch_order_book(symbol, limit=limit)
            bids = ob.get("bids") or []
            asks = ob.get("asks") or []
            best_bid = float(bids[0][0]) if bids else 0.0
            best_ask = float(asks[0][0]) if asks else 0.0
            mid = (best_bid + best_ask) / 2.0 if (best_bid > 0 and best_ask > 0) else max(best_bid, best_ask, 1.0)
            spread_bps = ((best_ask - best_bid) / mid) * 10_000.0 if (best_bid > 0 and best_ask > 0) else 0.0
            bid_vol = sum(float(b[1]) * float(b[0]) for b in bids[:5])
            ask_vol = sum(float(a[1]) * float(a[0]) for a in asks[:5])
            imbalance = (bid_vol - ask_vol) / (bid_vol + ask_vol) if (bid_vol + ask_vol) > 0 else 0.0
            res = {
                "symbol": symbol,
                "bestBid": round(best_bid, 4),
                "bestAsk": round(best_ask, 4),
                "spreadBps": round(spread_bps, 2),
                "bidDepthUsd": round(bid_vol, 2),
                "askDepthUsd": round(ask_vol, 2),
                "imbalance": round(imbalance, 3),
                "source": "bitget_orderbook",
            }
            self._record_api(
                "GET",
                f"/api/v2/spot/market/orderbook?symbol={symbol}&limit={limit}",
                "spot",
                "public",
                {"symbol": symbol, "limit": limit},
                {"spreadBps": res["spreadBps"], "imbalance": res["imbalance"]},
                True,
                t0,
            )
            return res
        except Exception as e:
            log.debug(f"fetch_order_book failed for {symbol}, falling back to ticker: {e}")
            t = await self.fetch_ticker(symbol)
            last = float(t.get("last") or 0.0)
            bid = float(t.get("bid") or last * 0.9998)
            ask = float(t.get("ask") or last * 1.0002)
            mid = (bid + ask) / 2.0 if (bid > 0 and ask > 0) else max(last, 1.0)
            spread_bps = ((ask - bid) / mid) * 10_000.0 if (bid > 0 and ask > 0) else 4.0
            return {
                "symbol": symbol,
                "bestBid": round(bid, 4),
                "bestAsk": round(ask, 4),
                "spreadBps": round(spread_bps, 2),
                "bidDepthUsd": 0.0,
                "askDepthUsd": 0.0,
                "imbalance": 0.0,
                "source": "ticker_fallback",
            }

    # ── Order Execution ──────────────────────────────────────────────────────

    async def watch_ticker(self, symbol: str, callback):
        """Stream ticks via REST polling."""
        while True:
            try:
                t = await self.fetch_ticker(symbol)
                callback(
                    {
                        "symbol": symbol,
                        "price": t["last"],
                        "ts": t.get("timestamp", int(datetime.now(timezone.utc).timestamp() * 1000)),
                    }
                )
            except Exception as e:
                log.warning(f"tick poll error {symbol}: {e}")
            await asyncio.sleep(2.0)

    async def lookup_order_by_client_id(self, symbol: str, client_order_id: str) -> Optional[dict]:
        """Query the exchange by clientOrderId after a timeout — never blindly retry orders."""
        if self.paper or not self._has_keys or not client_order_id:
            return None
        cid = client_order_id[:40]
        try:
            order = await self.ex.fetch_order(None, symbol, params={"clientOid": cid})
            if order and order.get("id"):
                return order
        except Exception:
            pass
        for fetcher in (self.ex.fetch_open_orders, self.ex.fetch_closed_orders):
            try:
                rows = await fetcher(symbol, limit=20)
                for r in rows or []:
                    if r.get("clientOrderId") == cid or (r.get("info") or {}).get("clientOid") == cid:
                        return r
            except Exception:
                continue
        return None

    async def place_order(
        self,
        symbol: str,
        side: str,
        size: float,
        order_type: str = "market",
        price: Optional[float] = None,
        product: str = "futures",
        leverage: float = 1.0,
        margin_mode: str = "isolated",
        client_order_id: Optional[str] = None,
    ) -> dict:
        t0 = time.perf_counter()
        if self.paper or not self._has_keys:
            res = await self._paper_order(symbol, side, size, price, product, leverage, margin_mode)
            self._record_api(
                "POST",
                f"/paper/{product}/order",
                product,
                "paper",
                {"symbol": symbol, "side": side, "size": round(size, 6), "leverage": leverage, "clientOid": client_order_id},
                res,
                True,
                t0,
            )
            return res

        try:
            params: dict = {}
            if client_order_id:
                params["clientOid"] = client_order_id[:40]
            if product == "futures":
                params["marginMode"] = margin_mode
                try:
                    await self.ex.set_leverage(int(leverage), symbol, {"marginMode": margin_mode})
                except Exception as lev_err:
                    log.warning(f"set_leverage failed for {symbol}: {lev_err}")
            res = await self.ex.create_order(symbol, order_type, side, size, price, params=params)
            self.consecutive_errors = 0
            self.last_success_ts = time.time()
            self._record_api(
                "POST",
                f"/api/v2/{product}/trade/place-order",
                product,
                "signed",
                {"symbol": symbol, "side": side, "size": size, "type": order_type, "clientOid": client_order_id},
                {"id": res.get("id"), "status": res.get("status")},
                True,
                t0,
            )
            return res
        except Exception as e:
            self.consecutive_errors += 1
            self.last_error = str(e)
            # Timeout / ambiguous network recovery: query exchange by clientOid before failing!
            if client_order_id:
                recovered = await self.lookup_order_by_client_id(symbol, client_order_id)
                if recovered:
                    log.warning(
                        f"[idempotency] Recovered live order {recovered.get('id')} via clientOid={client_order_id} after error: {e}"
                    )
                    self.consecutive_errors = 0
                    self.last_success_ts = time.time()
                    return recovered
            self._record_api(
                "POST",
                f"/api/v2/{product}/trade/place-order",
                product,
                "signed",
                {"symbol": symbol, "side": side, "size": size, "clientOid": client_order_id},
                {"error": str(e)},
                False,
                t0,
            )
            raise

    async def place_protective_stop(
        self,
        symbol: str,
        position_side: str,
        size: float,
        stop_price: float,
        product: str = "futures",
        margin_mode: str = "isolated",
    ) -> dict:
        """Place an exchange-native protective stop-loss (dead-man's switch) in LIVE mode."""
        if stop_price <= 0 or size <= 0:
            return {"ok": False, "mode": "skipped", "reason": "invalid stop/size"}
        if self.paper or not self._has_keys:
            return {"ok": True, "mode": "paper_local", "stopPrice": stop_price}

        close_side = "sell" if position_side.upper() == "LONG" else "buy"
        t0 = time.perf_counter()
        try:
            params: dict = {"stopLossPrice": stop_price, "triggerPrice": stop_price, "reduceOnly": True}
            if product == "futures":
                params["marginMode"] = margin_mode
            res = await self.ex.create_order(symbol, "market", close_side, size, None, params=params)
            self._record_api(
                "POST",
                f"/api/v2/{product}/trade/place-plan-order",
                product,
                "signed",
                {"symbol": symbol, "side": close_side, "stopPrice": stop_price, "size": size},
                {"id": res.get("id"), "status": res.get("status")},
                True,
                t0,
            )
            return {"ok": True, "mode": "exchange_native", "exchangeStopId": res.get("id"), "stopPrice": stop_price}
        except Exception as e:
            log.warning(f"[dead-mans-switch] Exchange-native SL placement failed for {symbol} @ {stop_price}: {e}")
            self._record_api(
                "POST",
                f"/api/v2/{product}/trade/place-plan-order",
                product,
                "signed",
                {"symbol": symbol, "side": close_side, "stopPrice": stop_price},
                {"error": str(e)},
                False,
                t0,
            )
            return {"ok": False, "mode": "local_fallback", "error": str(e), "stopPrice": stop_price}

    async def _paper_order(
        self,
        symbol: str,
        side: str,
        size: float,
        price: Optional[float],
        product: str = "futures",
        leverage: float = 1.0,
        margin_mode: str = "isolated",
    ) -> dict:
        """Simulate fill at current market price."""
        if price is None or price == 0.0:
            try:
                t = await self.fetch_ticker(symbol)
                price = t["last"]
            except Exception:
                price = 0.0

        self._positions[symbol] = {
            "symbol": symbol,
            "side": side,
            "size": size,
            "entry": price,
            "product": product,
            "leverage": leverage if product == "futures" else 1.0,
            "marginMode": margin_mode if product == "futures" else "cash",
        }
        log.info(
            f"[paper:{product}] {side.upper()} {size:.6f} {symbol} @ ${price:.2f}"
            + (f" ({leverage:.0f}x {margin_mode})" if product == "futures" else "")
        )
        return {
            "id": f"paper-{int(time.time()*1000)}",
            "status": "closed",
            "symbol": symbol,
            "side": side,
            "size": size,
            "price": price,
            "product": product,
            "leverage": leverage if product == "futures" else 1.0,
        }

    async def close_position(self, symbol: str) -> dict:
        pos = self._positions.pop(symbol, None)
        if not pos:
            return {"ok": False, "reason": "no position"}
        return {"ok": True, "closed": pos}

    async def close(self):
        try:
            await self.ex.close()
        except Exception:
            pass
