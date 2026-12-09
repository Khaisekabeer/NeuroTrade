"""3NF Normalized Persistence Layer — Supabase PostgreSQL (REST) with automatic local SQLite fallback.

How it works:
  - When SUPABASE_URL + SUPABASE_KEY (or SUPABASE_SERVICE_ROLE_KEY) are set in backend/.env,
    every operation syncs directly to your Supabase PostgreSQL 3NF tables via PostgREST.
  - When Supabase env vars are absent (or unreachable), seamlessly falls back to a local
    3NF SQLite database at backend/data/neurotrade.db with the exact same normalized schema.
  - All exchange API keys/secrets/passphrases are encrypted at rest with Fernet (AES + HMAC)
    before ever touching SQLite or Supabase.
"""
from __future__ import annotations
from contextlib import contextmanager
import json
import logging
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Iterator, Optional

from cryptography.fernet import Fernet

from shared.config import cfg

log = logging.getLogger("database")

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DATA_DIR = os.path.join(_BACKEND_DIR, "data")
_SQLITE_PATH = os.path.join(_DATA_DIR, "neurotrade.db")
_KEY_PATH = os.path.join(_DATA_DIR, ".master.key")

DEFAULT_EXCHANGES = [
    ("bitget", "Bitget Exchange", 1, 1, 1, 2.0, 6.0),
    ("binance", "Binance Exchange", 1, 1, 1, 2.0, 5.0),
    ("bybit", "Bybit Exchange", 1, 1, 1, 2.0, 5.5),
    ("yfinance_paper", "Yahoo Finance (Stocks & Crypto Paper)", 1, 0, 0, 0.0, 10.0),
    ("zerodha", "Zerodha Kite (NSE India)", 1, 1, 1, 3.0, 15.0),
]

DEFAULT_STRATEGIES = [
    {
        "id": "strat-ema-rsi",
        "name": "EMA Crossover + RSI Filter",
        "description": "Classic trend-following momentum: goes LONG when EMA(12) > EMA(26) and RSI is constructive (45-70); SHORT on bearish cross.",
        "symbol": "BTC-USD",
        "timeframe": "1d",
        "code_python": '''def generate_signals(df):
    """Return a DataFrame with columns: signal (-1..1), confidence (0..1), reason."""
    close = df["close"].astype(float)
    ema_fast = ta.trend.EMAIndicator(close, window=12).ema_indicator()
    ema_slow = ta.trend.EMAIndicator(close, window=26).ema_indicator()
    rsi = ta.momentum.RSIIndicator(close, window=14).rsi()

    spread = ((ema_fast - ema_slow) / ema_slow).fillna(0.0)
    signal = pd.Series(0.0, index=df.index)
    signal[(spread > 0.002) & (rsi > 45) & (rsi < 72)] = 0.8
    signal[(spread < -0.002) & (rsi < 55) & (rsi > 28)] = -0.8

    conf = (spread.abs() * 25.0).clip(0.2, 0.95)
    reason = "EMA(12/26) trend alignment confirmed by RSI(14)"
    return pd.DataFrame({"signal": signal, "confidence": conf, "reason": reason}, index=df.index)
''',
    },
    {
        "id": "strat-bb-reversion",
        "name": "Bollinger Mean Reversion",
        "description": "Buys oversold dips below lower Bollinger Band (20, 2σ) when RSI < 35 and exits or shorts overbought spikes above upper band.",
        "symbol": "RELIANCE.NS",
        "timeframe": "1d",
        "code_python": '''def generate_signals(df):
    """Mean-reversion around 20-bar Bollinger Bands."""
    close = df["close"].astype(float)
    bb = ta.volatility.BollingerBands(close, window=20, window_dev=2)
    rsi = ta.momentum.RSIIndicator(close, window=14).rsi()
    rng = (bb.bollinger_hband() - bb.bollinger_lband()).replace(0, np.nan)
    pct_b = ((close - bb.bollinger_lband()) / rng).fillna(0.5)

    signal = pd.Series(0.0, index=df.index)
    signal[(pct_b < 0.12) & (rsi < 38)] = 0.9
    signal[(pct_b > 0.88) & (rsi > 62)] = -0.9

    conf = ((pct_b - 0.5).abs() * 2.0).clip(0.15, 0.95)
    reason = "Bollinger %B extreme mean-reversion setup"
    return pd.DataFrame({"signal": signal, "confidence": conf, "reason": reason}, index=df.index)
''',
    },
    {
        "id": "strat-vol-breakout",
        "name": "ATR Volatility Breakout",
        "description": "Donchian 20-bar channel breakout filtered by rising volume z-score — captures strong directional moves on crypto & NSE stocks.",
        "symbol": "ETH-USD",
        "timeframe": "1d",
        "code_python": '''def generate_signals(df):
    """20-bar Donchian breakout confirmed by above-average volume."""
    close = df["close"].astype(float)
    high20 = df["high"].astype(float).rolling(20).max().shift(1)
    low20 = df["low"].astype(float).rolling(20).min().shift(1)
    vol = df["volume"].astype(float)
    vol_ratio = (vol / vol.rolling(20).mean().replace(0, np.nan)).fillna(1.0)

    signal = pd.Series(0.0, index=df.index)
    signal[(close > high20) & (vol_ratio > 1.1)] = 0.85
    signal[(close < low20) & (vol_ratio > 1.1)] = -0.85

    conf = (vol_ratio / 2.5).clip(0.25, 0.95)
    reason = "20-bar channel breakout with volume expansion"
    return pd.DataFrame({"signal": signal, "confidence": conf, "reason": reason}, index=df.index)
''',
    },
]


def _get_fernet() -> Fernet:
    """Load or generate a Fernet encryption key (stored in env or local gitignored file)."""
    env_key = os.getenv("MASTER_ENCRYPTION_KEY", "").strip()
    if env_key:
        return Fernet(env_key.encode("utf-8"))
    os.makedirs(_DATA_DIR, exist_ok=True)
    if os.path.exists(_KEY_PATH):
        with open(_KEY_PATH, "rb") as fh:
            key = fh.read().strip()
        return Fernet(key)
    key = Fernet.generate_key()
    with open(_KEY_PATH, "wb") as fh:
        fh.write(key)
    return Fernet(key)


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except Exception:
        return ""


def mask_secret(plaintext: str) -> str:
    s = (plaintext or "").strip()
    if not s:
        return "not-set"
    if len(s) <= 8:
        return s[:2] + "****"
    return f"{s[:4]}••••{s[-4:]}"


class _SupabaseRest:
    """Minimal zero-dependency PostgREST client for Supabase PostgreSQL."""

    def __init__(self, url: str, key: str):
        self.base = url.rstrip("/") + "/rest/v1"
        self.key = key

    def _req(
        self,
        method: str,
        table: str,
        params: Optional[dict[str, str]] = None,
        body: Any = None,
        prefer: str = "return=representation",
    ) -> Any:
        qs = f"?{urllib.parse.urlencode(params)}" if params else ""
        url = f"{self.base}/{table}{qs}"
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "Prefer": prefer,
        }
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else []

    def select(self, table: str, params: Optional[dict[str, str]] = None) -> list[dict]:
        return self._req("GET", table, params=params) or []

    def upsert(self, table: str, rows: dict | list[dict], on_conflict: str = "id") -> Any:
        return self._req(
            "POST",
            table,
            params={"on_conflict": on_conflict},
            body=rows,
            prefer="resolution=merge-duplicates,return=representation",
        )

    def update(self, table: str, match: dict[str, str], body: dict) -> Any:
        params = {k: f"eq.{v}" for k, v in match.items()}
        return self._req("PATCH", table, params=params, body=body)

    def delete(self, table: str, match: dict[str, str]) -> Any:
        params = {k: f"eq.{v}" for k, v in match.items()}
        return self._req("DELETE", table, params=params)


class Database:
    """Normalized 3NF repository with Supabase primary + local SQLite fallback."""

    def __init__(self, sqlite_path: Optional[str] = None, enable_supabase: bool = True):
        self.sqlite_path = sqlite_path or _SQLITE_PATH
        os.makedirs(os.path.dirname(self.sqlite_path), exist_ok=True)
        self._init_sqlite()

        sb_url = os.getenv("SUPABASE_URL", "").strip() if enable_supabase else ""
        sb_key = (
            os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
            or os.getenv("SUPABASE_KEY", "").strip()
        )
        self.supabase: Optional[_SupabaseRest] = None
        self.backend_name: str = "sqlite"
        self.supabase_error: Optional[str] = None

        if sb_url and sb_key:
            try:
                sb = _SupabaseRest(sb_url, sb_key)
                # Verify connectivity + schema existence
                sb.select("exchanges", {"select": "code", "limit": "1"})
                self.supabase = sb
                self.backend_name = "supabase"
                log.info(f"[db] Connected to Supabase PostgreSQL ({sb_url})")
                self._seed_supabase_defaults()
            except Exception as e:
                self.supabase_error = str(e)
                log.warning(
                    f"[db] Supabase configured but not ready ({e}) — using local 3NF SQLite fallback. "
                    "Run backend/supabase_schema.sql in Supabase SQL Editor to enable cloud sync."
                )
        else:
            log.info(f"[db] Local 3NF SQLite ready at {self.sqlite_path} (set SUPABASE_URL + SUPABASE_KEY to sync to Supabase)")

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """ACID SQLite connection (WAL + synchronous=FULL + foreign keys + guaranteed close)."""
        conn = sqlite3.connect(self.sqlite_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = FULL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_sqlite(self):
        with self._conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS exchanges (
                    code TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    supports_spot INTEGER NOT NULL DEFAULT 1,
                    supports_futures INTEGER NOT NULL DEFAULT 0,
                    supports_shorting INTEGER NOT NULL DEFAULT 0,
                    default_maker_bps REAL NOT NULL DEFAULT 2.0,
                    default_taker_bps REAL NOT NULL DEFAULT 6.0
                );
                CREATE TABLE IF NOT EXISTS exchange_credentials (
                    id TEXT PRIMARY KEY,
                    exchange_code TEXT NOT NULL REFERENCES exchanges(code) ON DELETE CASCADE,
                    label TEXT NOT NULL,
                    environment TEXT NOT NULL DEFAULT 'paper',
                    api_key_enc TEXT NOT NULL DEFAULT '',
                    api_secret_enc TEXT NOT NULL DEFAULT '',
                    passphrase_enc TEXT NOT NULL DEFAULT '',
                    key_masked TEXT NOT NULL DEFAULT 'not-set',
                    is_active INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS assets (
                    canonical_symbol TEXT PRIMARY KEY,
                    asset_class TEXT NOT NULL DEFAULT 'crypto',
                    sector TEXT NOT NULL DEFAULT 'General',
                    yf_ticker TEXT NOT NULL,
                    quote_currency TEXT NOT NULL DEFAULT 'USDT'
                );
                CREATE TABLE IF NOT EXISTS portfolios (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT 'NeuroTrade Primary Paper Portfolio',
                    mode TEXT NOT NULL DEFAULT 'paper',
                    product TEXT NOT NULL DEFAULT 'futures',
                    margin_mode TEXT NOT NULL DEFAULT 'isolated',
                    leverage REAL NOT NULL DEFAULT 3.0,
                    starting_capital REAL NOT NULL DEFAULT 100000.0,
                    cash_balance REAL NOT NULL DEFAULT 100000.0,
                    peak_equity REAL NOT NULL DEFAULT 100000.0,
                    realized_pnl REAL NOT NULL DEFAULT 0.0,
                    max_risk_per_trade REAL NOT NULL DEFAULT 0.02,
                    max_total_exposure REAL NOT NULL DEFAULT 0.60,
                    max_drawdown REAL NOT NULL DEFAULT 0.15,
                    leverage_cap REAL NOT NULL DEFAULT 5.0,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS positions (
                    id TEXT PRIMARY KEY,
                    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL DEFAULT 0,
                    take_profit REAL NOT NULL DEFAULT 0,
                    product TEXT NOT NULL DEFAULT 'futures',
                    leverage REAL NOT NULL DEFAULT 1.0,
                    confidence REAL NOT NULL DEFAULT 0.5,
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    opened_at INTEGER NOT NULL,
                    closed_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS trades (
                    id TEXT PRIMARY KEY,
                    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    exit_price REAL,
                    status TEXT NOT NULL,
                    pnl REAL,
                    pnl_pct REAL,
                    confidence REAL NOT NULL DEFAULT 0.5,
                    stop_loss REAL NOT NULL DEFAULT 0,
                    take_profit REAL NOT NULL DEFAULT 0,
                    rationale TEXT NOT NULL DEFAULT '',
                    opened_at INTEGER NOT NULL,
                    closed_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS order_events (
                    id TEXT PRIMARY KEY,
                    client_order_id TEXT UNIQUE NOT NULL,
                    trade_id TEXT NOT NULL,
                    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                    symbol TEXT NOT NULL,
                    action TEXT NOT NULL,
                    side TEXT NOT NULL,
                    order_type TEXT NOT NULL DEFAULT 'market',
                    qty REAL NOT NULL,
                    requested_price REAL NOT NULL DEFAULT 0,
                    fill_price REAL NOT NULL,
                    fee_usd REAL NOT NULL DEFAULT 0,
                    slippage_bps REAL NOT NULL DEFAULT 0,
                    exchange_order_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'FILLED',
                    reason TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_order_events_client
                    ON order_events(client_order_id);
                CREATE INDEX IF NOT EXISTS idx_order_events_trade
                    ON order_events(trade_id);
                CREATE TABLE IF NOT EXISTS decision_cycles (
                    id TEXT PRIMARY KEY,
                    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                    cycle_num INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    signal TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    price REAL NOT NULL,
                    rationale TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_signals (
                    id TEXT PRIMARY KEY,
                    decision_cycle_id TEXT NOT NULL REFERENCES decision_cycles(id) ON DELETE CASCADE,
                    agent_name TEXT NOT NULL,
                    signal TEXT NOT NULL,
                    raw_score REAL NOT NULL DEFAULT 0,
                    confidence REAL NOT NULL DEFAULT 0,
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    rationale TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS portfolio_optimizations (
                    id TEXT PRIMARY KEY,
                    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                    method TEXT NOT NULL,
                    lookback_period TEXT NOT NULL,
                    capital REAL NOT NULL,
                    expected_return REAL NOT NULL,
                    expected_vol REAL NOT NULL,
                    sharpe_ratio REAL NOT NULL,
                    max_drawdown REAL NOT NULL,
                    benchmark_symbol TEXT NOT NULL DEFAULT '',
                    explanation_text TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS optimization_weights (
                    id TEXT PRIMARY KEY,
                    optimization_id TEXT NOT NULL REFERENCES portfolio_optimizations(id) ON DELETE CASCADE,
                    symbol TEXT NOT NULL,
                    target_weight REAL NOT NULL,
                    allocated_amount REAL NOT NULL,
                    annual_return REAL NOT NULL,
                    annual_vol REAL NOT NULL,
                    risk_contribution REAL NOT NULL,
                    reason TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS strategies (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    code_python TEXT NOT NULL,
                    symbol TEXT NOT NULL DEFAULT 'BTC-USD',
                    timeframe TEXT NOT NULL DEFAULT '1d',
                    is_active INTEGER NOT NULL DEFAULT 0,
                    last_sharpe REAL,
                    last_return_pct REAL,
                    last_max_dd_pct REAL,
                    last_trades INTEGER,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            c.executemany(
                "INSERT OR IGNORE INTO exchanges VALUES (?, ?, ?, ?, ?, ?, ?)",
                DEFAULT_EXCHANGES,
            )
            now_ms = int(time.time() * 1000)
            c.execute(
                """
                INSERT OR IGNORE INTO portfolios
                (id, name, mode, product, margin_mode, leverage, starting_capital, cash_balance, peak_equity,
                 realized_pnl, max_risk_per_trade, max_total_exposure, max_drawdown, leverage_cap, updated_at)
                VALUES ('default', 'NeuroTrade Primary Paper Portfolio', 'paper', 'futures', 'isolated', 3.0,
                        ?, ?, ?, 0.0, ?, ?, ?, ?, ?)
                """,
                (
                    cfg.starting_capital,
                    cfg.starting_capital,
                    cfg.starting_capital,
                    cfg.max_risk_per_trade,
                    cfg.max_total_exposure,
                    cfg.max_drawdown,
                    cfg.leverage_cap,
                    now_ms,
                ),
            )
            for s in DEFAULT_STRATEGIES:
                c.execute(
                    """
                    INSERT OR IGNORE INTO strategies
                    (id, name, description, code_python, symbol, timeframe, is_active, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (s["id"], s["name"], s["description"], s["code_python"], s["symbol"], s["timeframe"], now_ms),
                )

    def _seed_supabase_defaults(self):
        if not self.supabase:
            return
        try:
            now_ms = int(time.time() * 1000)
            existing = self.supabase.select("strategies", {"select": "id", "limit": "1"})
            if not existing:
                rows = [{**s, "is_active": False, "updated_at": now_ms} for s in DEFAULT_STRATEGIES]
                self.supabase.upsert("strategies", rows)
        except Exception as e:
            log.debug(f"[db] supabase seed check skipped: {e}")

    def status(self) -> dict:
        return {
            "backend": self.backend_name,
            "supabaseConfigured": bool(os.getenv("SUPABASE_URL") and (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY"))),
            "supabaseConnected": self.supabase is not None,
            "supabaseError": self.supabase_error,
            "normalForm": "3NF (11 normalized tables)",
            "encryption": "Fernet AES-128-CBC + HMAC-SHA256",
        }

    # ── Exchanges & Encrypted Credentials ─────────────────────────────────────

    def list_exchanges(self) -> list[dict]:
        if self.supabase:
            try:
                return self.supabase.select("exchanges", {"select": "*", "order": "code.asc"})
            except Exception as e:
                log.warning(f"[db] supabase list_exchanges failed: {e}")
        with self._conn() as c:
            rows = c.execute("SELECT * FROM exchanges ORDER BY code ASC").fetchall()
            return [
                {
                    "code": r["code"],
                    "name": r["name"],
                    "supports_spot": bool(r["supports_spot"]),
                    "supports_futures": bool(r["supports_futures"]),
                    "supports_shorting": bool(r["supports_shorting"]),
                    "default_maker_bps": r["default_maker_bps"],
                    "default_taker_bps": r["default_taker_bps"],
                }
                for r in rows
            ]

    def list_credentials(self) -> list[dict]:
        if self.supabase:
            try:
                rows = self.supabase.select(
                    "exchange_credentials",
                    {
                        "select": "id,exchange_code,label,environment,key_masked,is_active,created_at",
                        "order": "created_at.desc",
                    },
                )
                return rows
            except Exception as e:
                log.warning(f"[db] supabase list_credentials failed: {e}")
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, exchange_code, label, environment, key_masked, is_active, created_at "
                "FROM exchange_credentials ORDER BY created_at DESC"
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "exchange_code": r["exchange_code"],
                    "label": r["label"],
                    "environment": r["environment"],
                    "key_masked": r["key_masked"],
                    "is_active": bool(r["is_active"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def save_credential(
        self,
        exchange_code: str,
        label: str,
        environment: str,
        api_key: str,
        api_secret: str,
        passphrase: str = "",
        activate: bool = True,
    ) -> dict:
        cid = f"cred-{uuid.uuid4().hex[:10]}"
        now_ms = int(time.time() * 1000)
        key_enc = encrypt_secret(api_key)
        sec_enc = encrypt_secret(api_secret)
        pass_enc = encrypt_secret(passphrase)
        masked = mask_secret(api_key)

        with self._conn() as c:
            if activate:
                c.execute("UPDATE exchange_credentials SET is_active = 0")
            c.execute(
                """
                INSERT INTO exchange_credentials
                (id, exchange_code, label, environment, api_key_enc, api_secret_enc, passphrase_enc, key_masked, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, exchange_code, label, environment, key_enc, sec_enc, pass_enc, masked, 1 if activate else 0, now_ms),
            )

        if self.supabase:
            try:
                if activate:
                    self.supabase.update("exchange_credentials", {"is_active": "true"}, {"is_active": False})
                self.supabase.upsert(
                    "exchange_credentials",
                    {
                        "id": cid,
                        "exchange_code": exchange_code,
                        "label": label,
                        "environment": environment,
                        "api_key_enc": key_enc,
                        "api_secret_enc": sec_enc,
                        "passphrase_enc": pass_enc,
                        "key_masked": masked,
                        "is_active": activate,
                    },
                )
            except Exception as e:
                log.warning(f"[db] supabase save_credential failed: {e}")

        return {
            "id": cid,
            "exchange_code": exchange_code,
            "label": label,
            "environment": environment,
            "key_masked": masked,
            "is_active": activate,
            "created_at": now_ms,
        }

    def activate_credential(self, cred_id: str) -> Optional[dict]:
        with self._conn() as c:
            c.execute("UPDATE exchange_credentials SET is_active = 0")
            c.execute("UPDATE exchange_credentials SET is_active = 1 WHERE id = ?", (cred_id,))
            row = c.execute("SELECT * FROM exchange_credentials WHERE id = ?", (cred_id,)).fetchone()
        if self.supabase:
            try:
                self.supabase.update("exchange_credentials", {"is_active": "true"}, {"is_active": False})
                self.supabase.update("exchange_credentials", {"id": cred_id}, {"is_active": True})
            except Exception as e:
                log.warning(f"[db] supabase activate_credential failed: {e}")
        return dict(row) if row else None

    def get_active_credential_decrypted(self) -> Optional[dict]:
        with self._conn() as c:
            row = c.execute(
                "SELECT * FROM exchange_credentials WHERE is_active = 1 ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "exchange_code": row["exchange_code"],
            "label": row["label"],
            "environment": row["environment"],
            "api_key": decrypt_secret(row["api_key_enc"]),
            "api_secret": decrypt_secret(row["api_secret_enc"]),
            "passphrase": decrypt_secret(row["passphrase_enc"]),
        }

    def delete_credential(self, cred_id: str):
        with self._conn() as c:
            c.execute("DELETE FROM exchange_credentials WHERE id = ?", (cred_id,))
        if self.supabase:
            try:
                self.supabase.delete("exchange_credentials", {"id": cred_id})
            except Exception as e:
                log.warning(f"[db] supabase delete_credential failed: {e}")

    # ── Portfolio, Positions, Trades & Decisions ──────────────────────────────

    def load_portfolio(self) -> Optional[dict]:
        if self.supabase:
            try:
                rows = self.supabase.select("portfolios", {"id": "eq.default", "limit": "1"})
                if rows:
                    return rows[0]
            except Exception as e:
                log.debug(f"[db] supabase load_portfolio fallback: {e}")
        with self._conn() as c:
            r = c.execute("SELECT * FROM portfolios WHERE id = 'default'").fetchone()
            return dict(r) if r else None

    def save_portfolio(self, state: dict):
        now_ms = int(time.time() * 1000)
        with self._conn() as c:
            c.execute(
                """
                UPDATE portfolios SET
                    mode=?, product=?, margin_mode=?, leverage=?,
                    cash_balance=?, peak_equity=?, realized_pnl=?,
                    max_risk_per_trade=?, max_total_exposure=?, max_drawdown=?, leverage_cap=?,
                    updated_at=?
                WHERE id = 'default'
                """,
                (
                    state.get("mode", "paper"),
                    state.get("product", "futures"),
                    state.get("margin_mode", "isolated"),
                    float(state.get("leverage", 3.0)),
                    float(state.get("cash_balance", cfg.starting_capital)),
                    float(state.get("peak_equity", cfg.starting_capital)),
                    float(state.get("realized_pnl", 0.0)),
                    float(state.get("max_risk_per_trade", cfg.max_risk_per_trade)),
                    float(state.get("max_total_exposure", cfg.max_total_exposure)),
                    float(state.get("max_drawdown", cfg.max_drawdown)),
                    float(state.get("leverage_cap", cfg.leverage_cap)),
                    now_ms,
                ),
            )
        if self.supabase:
            try:
                self.supabase.upsert(
                    "portfolios",
                    {
                        "id": "default",
                        "mode": state.get("mode", "paper"),
                        "product": state.get("product", "futures"),
                        "margin_mode": state.get("margin_mode", "isolated"),
                        "leverage": float(state.get("leverage", 3.0)),
                        "starting_capital": cfg.starting_capital,
                        "cash_balance": float(state.get("cash_balance", cfg.starting_capital)),
                        "peak_equity": float(state.get("peak_equity", cfg.starting_capital)),
                        "realized_pnl": float(state.get("realized_pnl", 0.0)),
                        "max_risk_per_trade": float(state.get("max_risk_per_trade", cfg.max_risk_per_trade)),
                        "max_total_exposure": float(state.get("max_total_exposure", cfg.max_total_exposure)),
                        "max_drawdown": float(state.get("max_drawdown", cfg.max_drawdown)),
                        "leverage_cap": float(state.get("leverage_cap", cfg.leverage_cap)),
                    },
                )
            except Exception as e:
                log.debug(f"[db] supabase save_portfolio failed: {e}")

    def record_trade(self, trade: dict):
        with self._conn() as c:
            c.execute(
                """
                INSERT OR REPLACE INTO trades
                (id, portfolio_id, symbol, side, qty, entry_price, exit_price, status,
                 pnl, pnl_pct, confidence, stop_loss, take_profit, rationale, opened_at, closed_at)
                VALUES (?, 'default', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade["id"],
                    trade["symbol"],
                    trade["side"],
                    float(trade["size"]),
                    float(trade["entryPrice"]),
                    trade.get("exitPrice"),
                    trade["status"],
                    trade.get("pnl"),
                    trade.get("pnlPct"),
                    float(trade.get("confidence", 0.5)),
                    float(trade.get("stopLoss", 0.0)),
                    float(trade.get("takeProfit", 0.0)),
                    str(trade.get("rationale", "")),
                    int(trade.get("openedAt", int(time.time() * 1000))),
                    trade.get("closedAt"),
                ),
            )
        if self.supabase:
            try:
                self.supabase.upsert(
                    "trades",
                    {
                        "id": trade["id"],
                        "portfolio_id": "default",
                        "symbol": trade["symbol"],
                        "side": trade["side"],
                        "qty": float(trade["size"]),
                        "entry_price": float(trade["entryPrice"]),
                        "exit_price": trade.get("exitPrice"),
                        "status": trade["status"],
                        "pnl": trade.get("pnl"),
                        "pnl_pct": trade.get("pnlPct"),
                        "confidence": float(trade.get("confidence", 0.5)),
                        "stop_loss": float(trade.get("stopLoss", 0.0)),
                        "take_profit": float(trade.get("takeProfit", 0.0)),
                        "rationale": str(trade.get("rationale", "")),
                        "opened_at": int(trade.get("openedAt", int(time.time() * 1000))),
                        "closed_at": trade.get("closedAt"),
                    },
                )
            except Exception as e:
                log.debug(f"[db] supabase record_trade failed: {e}")

    def list_trades(self, limit: int = 100) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM trades WHERE portfolio_id = 'default' ORDER BY opened_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "symbol": r["symbol"],
                    "side": r["side"],
                    "size": r["qty"],
                    "entryPrice": r["entry_price"],
                    "exitPrice": r["exit_price"],
                    "status": r["status"],
                    "pnl": r["pnl"],
                    "pnlPct": r["pnl_pct"],
                    "confidence": r["confidence"],
                    "stopLoss": r["stop_loss"],
                    "takeProfit": r["take_profit"],
                    "rationale": r["rationale"],
                    "openedAt": r["opened_at"],
                    "closedAt": r["closed_at"],
                }
                for r in rows
            ]

    def sync_open_positions(self, positions: dict[str, dict]):
        now_ms = int(time.time() * 1000)
        sb_rows: list[dict] = []
        with self._conn() as c:
            c.execute("UPDATE positions SET status = 'CLOSED', closed_at = ? WHERE portfolio_id = 'default' AND status = 'OPEN'", (now_ms,))
            for sym, p in positions.items():
                pid = p.get("id") or f"pos-{uuid.uuid4().hex[:10]}"
                opened_ms = int(p.get("opened_at", time.time()) * 1000)
                c.execute(
                    """
                    INSERT OR REPLACE INTO positions
                    (id, portfolio_id, symbol, side, qty, entry_price, stop_loss, take_profit,
                     product, leverage, confidence, status, opened_at, closed_at)
                    VALUES (?, 'default', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, NULL)
                    """,
                    (
                        pid,
                        sym,
                        p["side"],
                        float(p["size"]),
                        float(p["entry"]),
                        float(p.get("sl", 0.0)),
                        float(p.get("tp", 0.0)),
                        p.get("product", "futures"),
                        float(p.get("leverage", 1.0)),
                        float(p.get("confidence", 0.5)),
                        opened_ms,
                    ),
                )
                sb_rows.append(
                    {
                        "id": pid,
                        "portfolio_id": "default",
                        "symbol": sym,
                        "side": p["side"],
                        "qty": float(p["size"]),
                        "entry_price": float(p["entry"]),
                        "stop_loss": float(p.get("sl", 0.0)),
                        "take_profit": float(p.get("tp", 0.0)),
                        "product": p.get("product", "futures"),
                        "leverage": float(p.get("leverage", 1.0)),
                        "confidence": float(p.get("confidence", 0.5)),
                        "status": "OPEN",
                        "opened_at": opened_ms,
                        "closed_at": None,
                    }
                )
        if self.supabase:
            try:
                self.supabase.update(
                    "positions",
                    {"portfolio_id": "default", "status": "OPEN"},
                    {"status": "CLOSED", "closed_at": now_ms},
                )
                if sb_rows:
                    self.supabase.upsert("positions", sb_rows)
            except Exception as e:
                log.debug(f"[db] supabase sync_open_positions failed: {e}")

    def load_open_positions(self) -> dict[str, dict]:
        if self.supabase:
            try:
                rows = self.supabase.select(
                    "positions",
                    {"portfolio_id": "eq.default", "status": "eq.OPEN"},
                )
                out: dict[str, dict] = {}
                for r in rows:
                    out[r["symbol"]] = {
                        "id": r["id"],
                        "side": r["side"],
                        "size": float(r["qty"]),
                        "entry": float(r["entry_price"]),
                        "sl": float(r["stop_loss"]),
                        "tp": float(r["take_profit"]),
                        "product": r["product"],
                        "leverage": float(r["leverage"]),
                        "confidence": float(r["confidence"]),
                        "opened_at": float(r["opened_at"]) / 1000.0,
                    }
                return out
            except Exception as e:
                log.debug(f"[db] supabase load_open_positions fallback: {e}")
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM positions WHERE portfolio_id = 'default' AND status = 'OPEN'"
            ).fetchall()
            out: dict[str, dict] = {}
            for r in rows:
                out[r["symbol"]] = {
                    "id": r["id"],
                    "side": r["side"],
                    "size": float(r["qty"]),
                    "entry": float(r["entry_price"]),
                    "sl": float(r["stop_loss"]),
                    "tp": float(r["take_profit"]),
                    "product": r["product"],
                    "leverage": float(r["leverage"]),
                    "confidence": float(r["confidence"]),
                    "opened_at": float(r["opened_at"]) / 1000.0,
                }
            return out

    def record_decision_cycle(self, decision: dict):
        did = f"dec-{uuid.uuid4().hex[:10]}"
        ts = int(decision.get("ts", int(time.time() * 1000)))
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO decision_cycles
                (id, portfolio_id, cycle_num, symbol, signal, confidence, price, rationale, created_at)
                VALUES (?, 'default', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    did,
                    int(decision.get("cycle", 0)),
                    decision["symbol"],
                    decision["signal"],
                    float(decision.get("confidence", 0.0)),
                    float(decision.get("price", 0.0)),
                    str(decision.get("rationale", "")),
                    ts,
                ),
            )
            for agent_name, a in (decision.get("agents") or {}).items():
                c.execute(
                    """
                    INSERT INTO agent_signals
                    (id, decision_cycle_id, agent_name, signal, raw_score, confidence, metrics_json, rationale)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"sig-{uuid.uuid4().hex[:10]}",
                        did,
                        agent_name.upper(),
                        str(a.get("signal", "FLAT")),
                        float(a.get("score", a.get("probUp", 0.0)) or 0.0),
                        float(a.get("confidence", 0.0) or 0.0),
                        json.dumps(a.get("detail", {})),
                        str(a.get("rationale", "")),
                    ),
                )
        if self.supabase:
            try:
                self.supabase.upsert(
                    "decision_cycles",
                    {
                        "id": did,
                        "portfolio_id": "default",
                        "cycle_num": int(decision.get("cycle", 0)),
                        "symbol": decision["symbol"],
                        "signal": decision["signal"],
                        "confidence": float(decision.get("confidence", 0.0)),
                        "price": float(decision.get("price", 0.0)),
                        "rationale": str(decision.get("rationale", "")),
                        "created_at": ts,
                    },
                )
                sig_rows = [
                    {
                        "id": f"sig-{uuid.uuid4().hex[:10]}",
                        "decision_cycle_id": did,
                        "agent_name": agent_name.upper(),
                        "signal": str(a.get("signal", "FLAT")),
                        "raw_score": float(a.get("score", a.get("probUp", 0.0)) or 0.0),
                        "confidence": float(a.get("confidence", 0.0) or 0.0),
                        "metrics_json": json.dumps(a.get("detail", {})),
                        "rationale": str(a.get("rationale", "")),
                    }
                    for agent_name, a in (decision.get("agents") or {}).items()
                ]
                if sig_rows:
                    self.supabase.upsert("agent_signals", sig_rows)
            except Exception as e:
                log.debug(f"[db] supabase record_decision_cycle failed: {e}")

    def get_order_by_client_id(self, client_order_id: str) -> Optional[dict]:
        """Idempotency lookup: check if a client_order_id was already committed."""
        if not client_order_id:
            return None
        with self._conn() as c:
            r = c.execute(
                "SELECT * FROM order_events WHERE client_order_id = ? LIMIT 1",
                (client_order_id,),
            ).fetchone()
            return dict(r) if r else None

    def list_order_events(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM order_events WHERE portfolio_id = 'default' ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def commit_trade_atomic(
        self,
        portfolio_state: dict,
        positions: dict[str, dict],
        trade_obj: dict,
        order_event: dict,
    ) -> dict:
        """ACID settlement transaction: commits order_events + trades + positions + portfolios
        in a SINGLE BEGIN IMMEDIATE WAL transaction.

        If ANY constraint (e.g. duplicate client_order_id, FK, disk error) fails, SQLite rolls
        back ALL 4 writes together so account cash, positions, and ledger never diverge.
        """
        now_ms = int(time.time() * 1000)
        sb_pos_rows: list[dict] = []

        conn = sqlite3.connect(self.sqlite_path, timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = FULL;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("BEGIN IMMEDIATE;")

            # 1. Immutable order event ledger (enforces UNIQUE client_order_id!)
            conn.execute(
                """
                INSERT INTO order_events
                (id, client_order_id, trade_id, portfolio_id, symbol, action, side, order_type,
                 qty, requested_price, fill_price, fee_usd, slippage_bps, exchange_order_id,
                 status, reason, created_at)
                VALUES (?, ?, ?, 'default', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_event["id"],
                    order_event["clientOrderId"],
                    trade_obj["id"],
                    order_event["symbol"],
                    order_event["action"],
                    order_event["side"],
                    order_event.get("orderType", "market"),
                    float(order_event["qty"]),
                    float(order_event.get("requestedPrice", order_event["fillPrice"])),
                    float(order_event["fillPrice"]),
                    float(order_event.get("feeUsd", 0.0)),
                    float(order_event.get("slippageBps", 0.0)),
                    str(order_event.get("exchangeOrderId", "")),
                    str(order_event.get("status", "FILLED")),
                    str(order_event.get("reason", "")),
                    int(order_event.get("createdAt", now_ms)),
                ),
            )

            # 2. Trade lifecycle row (same trade_id transitions cleanly OPEN -> CLOSED!)
            conn.execute(
                """
                INSERT INTO trades
                (id, portfolio_id, symbol, side, qty, entry_price, exit_price, status,
                 pnl, pnl_pct, confidence, stop_loss, take_profit, rationale, opened_at, closed_at)
                VALUES (?, 'default', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    exit_price = excluded.exit_price,
                    status = excluded.status,
                    pnl = excluded.pnl,
                    pnl_pct = excluded.pnl_pct,
                    stop_loss = excluded.stop_loss,
                    take_profit = excluded.take_profit,
                    rationale = excluded.rationale,
                    closed_at = excluded.closed_at
                """,
                (
                    trade_obj["id"],
                    trade_obj["symbol"],
                    trade_obj["side"],
                    float(trade_obj["size"]),
                    float(trade_obj["entryPrice"]),
                    trade_obj.get("exitPrice"),
                    trade_obj["status"],
                    trade_obj.get("pnl"),
                    trade_obj.get("pnlPct"),
                    float(trade_obj.get("confidence", 0.5)),
                    float(trade_obj.get("stopLoss", 0.0)),
                    float(trade_obj.get("takeProfit", 0.0)),
                    str(trade_obj.get("rationale", "")),
                    int(trade_obj.get("openedAt", now_ms)),
                    trade_obj.get("closedAt"),
                ),
            )

            # 3. Positions snapshot synced atomically inside the exact same transaction
            conn.execute(
                "UPDATE positions SET status = 'CLOSED', closed_at = ? WHERE portfolio_id = 'default' AND status = 'OPEN'",
                (now_ms,),
            )
            for sym, p in positions.items():
                pid = p.get("id") or f"pos-{uuid.uuid4().hex[:10]}"
                opened_ms = int(p.get("opened_at", time.time()) * 1000)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO positions
                    (id, portfolio_id, symbol, side, qty, entry_price, stop_loss, take_profit,
                     product, leverage, confidence, status, opened_at, closed_at)
                    VALUES (?, 'default', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, NULL)
                    """,
                    (
                        pid,
                        sym,
                        p["side"],
                        float(p["size"]),
                        float(p["entry"]),
                        float(p.get("sl", 0.0)),
                        float(p.get("tp", 0.0)),
                        p.get("product", "futures"),
                        float(p.get("leverage", 1.0)),
                        float(p.get("confidence", 0.5)),
                        opened_ms,
                    ),
                )
                sb_pos_rows.append(
                    {
                        "id": pid,
                        "portfolio_id": "default",
                        "symbol": sym,
                        "side": p["side"],
                        "qty": float(p["size"]),
                        "entry_price": float(p["entry"]),
                        "stop_loss": float(p.get("sl", 0.0)),
                        "take_profit": float(p.get("tp", 0.0)),
                        "product": p.get("product", "futures"),
                        "leverage": float(p.get("leverage", 1.0)),
                        "confidence": float(p.get("confidence", 0.5)),
                        "status": "OPEN",
                        "opened_at": opened_ms,
                        "closed_at": None,
                    }
                )

            # 4. Portfolio cash / realized_pnl / peak_equity updated atomically
            conn.execute(
                """
                UPDATE portfolios SET
                    mode=?, product=?, margin_mode=?, leverage=?,
                    cash_balance=?, peak_equity=?, realized_pnl=?,
                    max_risk_per_trade=?, max_total_exposure=?, max_drawdown=?, leverage_cap=?,
                    updated_at=?
                WHERE id = 'default'
                """,
                (
                    portfolio_state.get("mode", "paper"),
                    portfolio_state.get("product", "futures"),
                    portfolio_state.get("margin_mode", "isolated"),
                    float(portfolio_state.get("leverage", 3.0)),
                    float(portfolio_state.get("cash_balance", cfg.starting_capital)),
                    float(portfolio_state.get("peak_equity", cfg.starting_capital)),
                    float(portfolio_state.get("realized_pnl", 0.0)),
                    float(portfolio_state.get("max_risk_per_trade", cfg.max_risk_per_trade)),
                    float(portfolio_state.get("max_total_exposure", cfg.max_total_exposure)),
                    float(portfolio_state.get("max_drawdown", cfg.max_drawdown)),
                    float(portfolio_state.get("leverage_cap", cfg.leverage_cap)),
                    now_ms,
                ),
            )
            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise
        finally:
            conn.close()

        # Best-effort cloud mirror to Supabase after durable local ACID commit
        if self.supabase:
            try:
                self.supabase.upsert(
                    "trades",
                    {
                        "id": trade_obj["id"],
                        "portfolio_id": "default",
                        "symbol": trade_obj["symbol"],
                        "side": trade_obj["side"],
                        "qty": float(trade_obj["size"]),
                        "entry_price": float(trade_obj["entryPrice"]),
                        "exit_price": trade_obj.get("exitPrice"),
                        "status": trade_obj["status"],
                        "pnl": trade_obj.get("pnl"),
                        "pnl_pct": trade_obj.get("pnlPct"),
                        "confidence": float(trade_obj.get("confidence", 0.5)),
                        "stop_loss": float(trade_obj.get("stopLoss", 0.0)),
                        "take_profit": float(trade_obj.get("takeProfit", 0.0)),
                        "rationale": str(trade_obj.get("rationale", "")),
                        "opened_at": int(trade_obj.get("openedAt", now_ms)),
                        "closed_at": trade_obj.get("closedAt"),
                    },
                )
                self.supabase.update(
                    "positions",
                    {"portfolio_id": "default", "status": "OPEN"},
                    {"status": "CLOSED", "closed_at": now_ms},
                )
                if sb_pos_rows:
                    self.supabase.upsert("positions", sb_pos_rows)
                self.supabase.upsert(
                    "portfolios",
                    {
                        "id": "default",
                        "mode": portfolio_state.get("mode", "paper"),
                        "product": portfolio_state.get("product", "futures"),
                        "margin_mode": portfolio_state.get("margin_mode", "isolated"),
                        "leverage": float(portfolio_state.get("leverage", 3.0)),
                        "starting_capital": cfg.starting_capital,
                        "cash_balance": float(portfolio_state.get("cash_balance", cfg.starting_capital)),
                        "peak_equity": float(portfolio_state.get("peak_equity", cfg.starting_capital)),
                        "realized_pnl": float(portfolio_state.get("realized_pnl", 0.0)),
                        "max_risk_per_trade": float(portfolio_state.get("max_risk_per_trade", cfg.max_risk_per_trade)),
                        "max_total_exposure": float(portfolio_state.get("max_total_exposure", cfg.max_total_exposure)),
                        "max_drawdown": float(portfolio_state.get("max_drawdown", cfg.max_drawdown)),
                        "leverage_cap": float(portfolio_state.get("leverage_cap", cfg.leverage_cap)),
                    },
                )
            except Exception as e:
                log.debug(f"[db] supabase mirror after atomic commit skipped: {e}")

        return order_event

    def reset_paper_data(self):
        with self._conn() as c:
            c.execute("DELETE FROM order_events WHERE portfolio_id = 'default'")
            c.execute("DELETE FROM positions WHERE portfolio_id = 'default'")
            c.execute("DELETE FROM trades WHERE portfolio_id = 'default'")
            c.execute("DELETE FROM decision_cycles WHERE portfolio_id = 'default'")
            c.execute(
                """
                UPDATE portfolios SET cash_balance=?, peak_equity=?, realized_pnl=0.0, updated_at=?
                WHERE id = 'default'
                """,
                (cfg.starting_capital, cfg.starting_capital, int(time.time() * 1000)),
            )
        if self.supabase:
            try:
                self.supabase.delete("positions", {"portfolio_id": "default"})
                self.supabase.delete("trades", {"portfolio_id": "default"})
                self.supabase.delete("decision_cycles", {"portfolio_id": "default"})
                self.supabase.update(
                    "portfolios",
                    {"id": "default"},
                    {
                        "cash_balance": cfg.starting_capital,
                        "peak_equity": cfg.starting_capital,
                        "realized_pnl": 0.0,
                    },
                )
            except Exception as e:
                log.debug(f"[db] supabase reset_paper_data failed: {e}")

    # ── Portfolio Optimizations ───────────────────────────────────────────────

    def save_optimization(self, result: dict) -> str:
        oid = f"opt-{uuid.uuid4().hex[:10]}"
        now_ms = int(time.time() * 1000)
        summary = result["summary"]
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO portfolio_optimizations
                (id, portfolio_id, method, lookback_period, capital, expected_return, expected_vol,
                 sharpe_ratio, max_drawdown, benchmark_symbol, explanation_text, created_at)
                VALUES (?, 'default', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    oid,
                    result["method"],
                    result["period"],
                    float(result["capital"]),
                    float(summary["expectedReturn"]),
                    float(summary["expectedVolatility"]),
                    float(summary["sharpeRatio"]),
                    float(summary["maxDrawdown"]),
                    str(result.get("benchmarkSymbol", "")),
                    str(result.get("explanation", "")),
                    now_ms,
                ),
            )
            for w in result["allocations"]:
                c.execute(
                    """
                    INSERT INTO optimization_weights
                    (id, optimization_id, symbol, target_weight, allocated_amount,
                     annual_return, annual_vol, risk_contribution, reason)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"ow-{uuid.uuid4().hex[:10]}",
                        oid,
                        w["symbol"],
                        float(w["weight"]),
                        float(w["allocatedAmount"]),
                        float(w["annualReturn"]),
                        float(w["annualVolatility"]),
                        float(w["riskContribution"]),
                        str(w["reason"]),
                    ),
                )
        if self.supabase:
            try:
                self.supabase.upsert(
                    "portfolio_optimizations",
                    {
                        "id": oid,
                        "portfolio_id": "default",
                        "method": result["method"],
                        "lookback_period": result["period"],
                        "capital": float(result["capital"]),
                        "expected_return": float(summary["expectedReturn"]),
                        "expected_vol": float(summary["expectedVolatility"]),
                        "sharpe_ratio": float(summary["sharpeRatio"]),
                        "max_drawdown": float(summary["maxDrawdown"]),
                        "benchmark_symbol": str(result.get("benchmarkSymbol", "")),
                        "explanation_text": str(result.get("explanation", "")),
                        "created_at": now_ms,
                    },
                )
                w_rows = [
                    {
                        "id": f"ow-{uuid.uuid4().hex[:10]}",
                        "optimization_id": oid,
                        "symbol": w["symbol"],
                        "target_weight": float(w["weight"]),
                        "allocated_amount": float(w["allocatedAmount"]),
                        "annual_return": float(w["annualReturn"]),
                        "annual_vol": float(w["annualVolatility"]),
                        "risk_contribution": float(w["riskContribution"]),
                        "reason": str(w["reason"]),
                    }
                    for w in result["allocations"]
                ]
                self.supabase.upsert("optimization_weights", w_rows)
            except Exception as e:
                log.debug(f"[db] supabase save_optimization failed: {e}")
        return oid

    def list_optimizations(self, limit: int = 10) -> list[dict]:
        with self._conn() as c:
            opts = c.execute(
                "SELECT * FROM portfolio_optimizations ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for o in opts:
                weights = c.execute(
                    "SELECT * FROM optimization_weights WHERE optimization_id = ? ORDER BY target_weight DESC",
                    (o["id"],),
                ).fetchall()
                out.append({**dict(o), "weights": [dict(w) for w in weights]})
            return out

    # ── Custom Python Strategies ──────────────────────────────────────────────

    def list_strategies(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM strategies ORDER BY updated_at DESC").fetchall()
            return [{**dict(r), "is_active": bool(r["is_active"])} for r in rows]

    def save_strategy(self, payload: dict) -> dict:
        sid = payload.get("id") or f"strat-{uuid.uuid4().hex[:8]}"
        now_ms = int(time.time() * 1000)
        row = {
            "id": sid,
            "name": str(payload.get("name", "Untitled Strategy")).strip() or "Untitled Strategy",
            "description": str(payload.get("description", "")),
            "code_python": str(payload.get("code_python", "")),
            "symbol": str(payload.get("symbol", "BTC-USD")),
            "timeframe": str(payload.get("timeframe", "1d")),
            "is_active": bool(payload.get("is_active", False)),
            "last_sharpe": payload.get("last_sharpe"),
            "last_return_pct": payload.get("last_return_pct"),
            "last_max_dd_pct": payload.get("last_max_dd_pct"),
            "last_trades": payload.get("last_trades"),
            "updated_at": now_ms,
        }
        with self._conn() as c:
            c.execute(
                """
                INSERT OR REPLACE INTO strategies
                (id, name, description, code_python, symbol, timeframe, is_active,
                 last_sharpe, last_return_pct, last_max_dd_pct, last_trades, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"], row["name"], row["description"], row["code_python"],
                    row["symbol"], row["timeframe"], 1 if row["is_active"] else 0,
                    row["last_sharpe"], row["last_return_pct"], row["last_max_dd_pct"],
                    row["last_trades"], row["updated_at"],
                ),
            )
        if self.supabase:
            try:
                self.supabase.upsert("strategies", row)
            except Exception as e:
                log.debug(f"[db] supabase save_strategy failed: {e}")
        return row

    def toggle_strategy(self, sid: str, active: bool) -> Optional[dict]:
        now_ms = int(time.time() * 1000)
        with self._conn() as c:
            c.execute("UPDATE strategies SET is_active = ?, updated_at = ? WHERE id = ?", (1 if active else 0, now_ms, sid))
            r = c.execute("SELECT * FROM strategies WHERE id = ?", (sid,)).fetchone()
        if self.supabase:
            try:
                self.supabase.update("strategies", {"id": sid}, {"is_active": active, "updated_at": now_ms})
            except Exception as e:
                log.debug(f"[db] supabase toggle_strategy failed: {e}")
        return ({**dict(r), "is_active": bool(r["is_active"])} if r else None)

    def delete_strategy(self, sid: str):
        with self._conn() as c:
            c.execute("DELETE FROM strategies WHERE id = ?", (sid,))
        if self.supabase:
            try:
                self.supabase.delete("strategies", {"id": sid})
            except Exception as e:
                log.debug(f"[db] supabase delete_strategy failed: {e}")


db = Database()
