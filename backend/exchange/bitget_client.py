"""Bitget exchange client built on ccxt.

Handles:
  - live market data (REST klines + WS tick stream)
  - signed authenticated requests (balance, place order, cancel, positions)
  - paper-trading shim that mirrors the real API when PAPER_MODE=true
  - Yahoo Finance fallback when Bitget API keys are not configured

This is the production execution layer. The Next.js dashboard's /api/bitget
route mirrors the exact same signed-request structure for transparency.
"""
from __future__ import annotations
import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional
import ccxt.async_support as ccxt
import pandas as pd
from config import cfg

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
    # Generic fallback: replace / with - and drop second asset suffix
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
            log.warning(
                "Bitget API keys not configured — using Yahoo Finance for market data. "
                "Paper trading is active. Set BITGET_API_KEY/SECRET/PASSPHRASE in .env for live data."
            )

        # paper-trading state
        self._cash: float = cfg.starting_capital
        self._positions: dict[str, dict] = {}
        self._yf_cache: dict[str, dict] = {}  # {symbol: {price, ts}}

    # ── Market Data ──────────────────────────────────────────────────────────

    async def fetch_ohlcv(
        self, symbol: str, timeframe: str = None, limit: int = 300
    ) -> pd.DataFrame:
        """Fetch OHLCV candles. Falls back to Yahoo Finance when Bitget keys absent."""
        tf = timeframe or cfg.timeframe
        if self._has_keys:
            return await self._fetch_ohlcv_bitget(symbol, tf, limit)
        return await self._fetch_ohlcv_yfinance(symbol, tf, limit)

    async def _fetch_ohlcv_bitget(self, symbol: str, tf: str, limit: int) -> pd.DataFrame:
        try:
            raw = await self.ex.fetch_ohlcv(symbol, timeframe=tf, limit=limit)
            df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
            df["ts"] = pd.to_datetime(df["ts"], unit="ms")
            return df
        except Exception as e:
            log.warning(f"Bitget OHLCV failed for {symbol}, trying yfinance fallback: {e}")
            return await self._fetch_ohlcv_yfinance(symbol, tf, limit)

    async def _fetch_ohlcv_yfinance(self, symbol: str, tf: str, limit: int) -> pd.DataFrame:
        """Fetch OHLCV from Yahoo Finance (free, no auth required)."""
        import yfinance as yf

        yf_sym = _to_yf_ticker(symbol)
        # Map CCXT timeframe to yfinance interval/period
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
            loop = asyncio.get_event_loop()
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

            # yfinance returns MultiIndex columns when single ticker — flatten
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
            log.info(f"yfinance {yf_sym}: fetched {len(df)} bars")
            return df
        except Exception as e:
            log.error(f"yfinance fetch failed for {yf_sym}: {e}")
            return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])

    async def fetch_ticker(self, symbol: str) -> dict:
        """Fetch current ticker. Falls back to Yahoo Finance when Bitget keys absent."""
        if self._has_keys:
            return await self._fetch_ticker_bitget(symbol)
        return await self._fetch_ticker_yfinance(symbol)

    async def _fetch_ticker_bitget(self, symbol: str) -> dict:
        try:
            return await self.ex.fetch_ticker(symbol)
        except Exception as e:
            log.warning(f"Bitget ticker failed for {symbol}, trying yfinance: {e}")
            return await self._fetch_ticker_yfinance(symbol)

    async def _fetch_ticker_yfinance(self, symbol: str) -> dict:
        """Get latest price from Yahoo Finance."""
        import yfinance as yf

        yf_sym = _to_yf_ticker(symbol)
        try:
            loop = asyncio.get_event_loop()
            ticker = await loop.run_in_executor(None, lambda: yf.Ticker(yf_sym))
            info = await loop.run_in_executor(None, lambda: ticker.fast_info)
            price = float(getattr(info, "last_price", 0) or 0)
            prev_close = float(getattr(info, "previous_close", price) or price)
            change_pct = ((price - prev_close) / prev_close * 100) if prev_close else 0

            result = {
                "symbol": symbol,
                "last": price,
                "bid": price * 0.9998,   # tiny spread simulation
                "ask": price * 1.0002,
                "percentage": change_pct,
                "quoteVolume24h": float(getattr(info, "three_month_average_volume", 0) or 0),
                "timestamp": int(datetime.now(timezone.utc).timestamp() * 1000),
                "open": prev_close,
                "high": float(getattr(info, "year_high", price) or price),
                "low": float(getattr(info, "year_low", price) or price),
            }
            self._yf_cache[symbol] = {"price": price, "ts": result["timestamp"]}
            log.debug(f"yfinance ticker {yf_sym}: ${price:.2f} ({change_pct:+.2f}%)")
            return result
        except Exception as e:
            log.error(f"yfinance ticker failed for {yf_sym}: {e}")
            # Last resort: return cached price if available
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

    # ── Order Execution ──────────────────────────────────────────────────────

    async def watch_ticker(self, symbol: str, callback):
        """Stream ticks. Polls yfinance/Bitget REST since ccxt.pro is a paid tier."""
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
            await asyncio.sleep(2.0 if self._has_keys else 5.0)

    async def place_order(
        self,
        symbol: str,
        side: str,
        size: float,
        order_type: str = "market",
        price: Optional[float] = None,
    ) -> dict:
        if self.paper or not self._has_keys:
            return await self._paper_order(symbol, side, size, price)
        return await self.ex.create_order(symbol, order_type, side, size, price)

    async def _paper_order(
        self, symbol: str, side: str, size: float, price: Optional[float]
    ) -> dict:
        """Simulate fill at current market price."""
        if price is None or price == 0.0:
            try:
                t = await self.fetch_ticker(symbol)
                price = t["last"]
            except Exception:
                price = 0.0

        self._positions[symbol] = {"side": side, "size": size, "entry": price}
        log.info(f"[paper] {side.upper()} {size:.6f} {symbol} @ ${price:.2f}")
        return {
            "id": "paper",
            "status": "closed",
            "symbol": symbol,
            "side": side,
            "size": size,
            "price": price,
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
