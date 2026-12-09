"""Persistent UTC Time-Series OHLCV Store.

Manages candle time series with strict financial time-series hygiene:
  - Normalized UTC millisecond primary key: (symbol, timeframe, open_time_ms)
  - Idempotent upserts (zero duplicate bars on overlapping fetches)
  - Explicit ingestion timestamp (ingest_ts) for point-in-time auditability
  - Gap detection & staleness checks per (symbol, timeframe)
  - Local SQLite time-series store at backend/data/ohlcv_store.db
"""
from __future__ import annotations
from contextlib import contextmanager
import logging
import os
import sqlite3
import time
from typing import Iterator, Optional

import pandas as pd

log = logging.getLogger("timeseries")

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DATA_DIR = os.path.join(_BACKEND_DIR, "data")
_TS_DB_PATH = os.path.join(_DATA_DIR, "ohlcv_store.db")

TF_MS: dict[str, int] = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


def timeframe_ms(tf: str) -> int:
    return TF_MS.get(tf, 300_000)


class TimeSeriesStore:
    def __init__(self, path: str = _TS_DB_PATH):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.path, timeout=15.0)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL;")
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def _init_db(self):
        with self._conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS ohlcv_bars (
                    symbol       TEXT NOT NULL,
                    timeframe    TEXT NOT NULL,
                    open_time_ms INTEGER NOT NULL,
                    open         REAL NOT NULL,
                    high         REAL NOT NULL,
                    low          REAL NOT NULL,
                    close        REAL NOT NULL,
                    volume       REAL NOT NULL,
                    ingest_ts    INTEGER NOT NULL,
                    PRIMARY KEY (symbol, timeframe, open_time_ms)
                );
                CREATE INDEX IF NOT EXISTS idx_ohlcv_lookup
                    ON ohlcv_bars(symbol, timeframe, open_time_ms DESC);
                """
            )

    def upsert_df(self, symbol: str, timeframe: str, df: pd.DataFrame) -> int:
        """Idempotently persist an OHLCV DataFrame (UTC epoch ms key)."""
        if df is None or df.empty:
            return 0
        now_ms = int(time.time() * 1000)
        has_ts_col = "ts" in df.columns
        rows = []
        for idx_val, r in df.iterrows():
            ts = r["ts"] if has_ts_col else idx_val
            if isinstance(ts, (int, float)):
                ts_ms = int(ts)
            else:
                t = pd.Timestamp(ts)
                if t.tzinfo is None:
                    t = t.tz_localize("UTC")
                else:
                    t = t.tz_convert("UTC")
                ts_ms = int(round(t.timestamp() * 1000))
            rows.append(
                (
                    symbol,
                    timeframe,
                    ts_ms,
                    float(r["open"]),
                    float(r["high"]),
                    float(r["low"]),
                    float(r["close"]),
                    float(r["volume"]),
                    now_ms,
                )
            )
        if not rows:
            return 0
        with self._conn() as c:
            c.executemany(
                """
                INSERT INTO ohlcv_bars
                (symbol, timeframe, open_time_ms, open, high, low, close, volume, ingest_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, timeframe, open_time_ms) DO UPDATE SET
                    open=excluded.open,
                    high=excluded.high,
                    low=excluded.low,
                    close=excluded.close,
                    volume=excluded.volume,
                    ingest_ts=excluded.ingest_ts
                """,
                rows,
            )
        return len(rows)

    def read_latest(self, symbol: str, timeframe: str, limit: int = 300) -> pd.DataFrame:
        with self._conn() as c:
            rows = c.execute(
                """
                SELECT open_time_ms, open, high, low, close, volume
                FROM ohlcv_bars
                WHERE symbol = ? AND timeframe = ?
                ORDER BY open_time_ms DESC
                LIMIT ?
                """,
                (symbol, timeframe, limit),
            ).fetchall()
        if not rows:
            return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
        rows = list(reversed(rows))
        df = pd.DataFrame(
            [
                {
                    "ts": pd.to_datetime(r["open_time_ms"], unit="ms", utc=True),
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": float(r["volume"]),
                }
                for r in rows
            ]
        )
        return df

    def stats(self, symbol: Optional[str] = None, timeframe: Optional[str] = None) -> list[dict]:
        """Return bar counts, time span, staleness, and missing-bar gap count per series."""
        where = []
        params: list = []
        if symbol:
            where.append("symbol = ?")
            params.append(symbol)
        if timeframe:
            where.append("timeframe = ?")
            params.append(timeframe)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        now_ms = int(time.time() * 1000)

        with self._conn() as c:
            groups = c.execute(
                f"""
                SELECT symbol, timeframe, COUNT(*) AS cnt,
                       MIN(open_time_ms) AS first_ts, MAX(open_time_ms) AS last_ts
                FROM ohlcv_bars {clause}
                GROUP BY symbol, timeframe
                ORDER BY symbol ASC, timeframe ASC
                """,
                params,
            ).fetchall()

            result = []
            for g in groups:
                step = timeframe_ms(g["timeframe"])
                span_bars = int((g["last_ts"] - g["first_ts"]) // step) + 1 if g["last_ts"] > g["first_ts"] else g["cnt"]
                gaps = max(0, span_bars - int(g["cnt"]))
                age_sec = max(0, int((now_ms - int(g["last_ts"])) / 1000))
                result.append(
                    {
                        "symbol": g["symbol"],
                        "timeframe": g["timeframe"],
                        "bars": int(g["cnt"]),
                        "firstTs": int(g["first_ts"]),
                        "lastTs": int(g["last_ts"]),
                        "ageSeconds": age_sec,
                        "isFresh": age_sec <= max(180, int(step / 1000) * 3),
                        "missingBars": gaps,
                    }
                )
            return result


ts_store = TimeSeriesStore()
