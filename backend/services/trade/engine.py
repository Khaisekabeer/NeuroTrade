"""Main orchestrator loop — the live trading engine.

Runs the 5-agent DAG cycle every `cycle_seconds`, monitors SL/TP exits every
`exit_check_seconds`, enforces Spot (long-only) vs Futures (long/short + leverage)
risk settings, and executes orders on Bitget (paper or live).

Usage:
  python orchestrator.py --symbols BTC/USDT,ETH/USDT --paper
  python orchestrator.py --symbols BTC/USDT --live   # REAL MONEY — caution!
"""
from __future__ import annotations
import argparse
import asyncio
from datetime import datetime, timezone
import logging
import time
import uuid
from typing import Optional

from shared import alerts
from shared.config import cfg
from shared.database import db
from services.trade.exchange.bitget_client import BitgetClient
from services.trade.agents import sentiment_agent, technical_agent, risk_agent, orchestrator_agent
from services.ml import ml_agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("orchestrator")


def _score_to_label(score: float, threshold: float = 0.12) -> str:
    if score > threshold:
        return "LONG"
    if score < -threshold:
        return "SHORT"
    return "FLAT"


class Engine:
    def __init__(self, symbols: list[str], paper: bool, ui_state: Optional[dict] = None):
        self.symbols = list(symbols)
        self.paper = paper
        self.client = BitgetClient(paper=paper)
        self.ml = ml_agent.MLAgent()
        self.cash = cfg.starting_capital
        self.positions: dict[str, dict] = {}
        self.pending_orders: dict[str, dict] = {}
        self.peak_equity = cfg.starting_capital
        self.realized_pnl = 0.0
        self.cycle = 0
        self.started_at = int(time.time() * 1000)
        # ACID isolation lock: serializes opens, closes, flips, modifications & limit fills
        self._tx_lock = asyncio.Lock()

        # Market / execution settings (synced dynamically from ui_state["risk"])
        self.product: str = "futures"      # "spot" | "futures"
        self.margin_mode: str = "isolated" # "isolated" | "cross"
        self.leverage: float = 3.0

        # Reference to the FastAPI server's ui_state dict (populated each cycle)
        self.ui_state: dict = ui_state if ui_state is not None else {}

        # Tier-1 Fail-Closed Operational Safeguards
        self.kill_switch_active: bool = False
        self.kill_switch_reason: str = ""
        self.kill_switch_at: Optional[int] = None
        self._daily_day: str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.daily_start_equity: float = cfg.starting_capital
        self.daily_loss_halted: bool = False
        self.reconciliation_ok: bool = True
        self.last_reconcile_ts: int = 0
        self.last_reconcile_issues: list[dict] = []
        self.last_candle_ts_by_symbol: dict[str, float] = {}
        self._last_reconcile_mono: float = 0.0

        # Hydrate persisted 3NF state from Supabase/SQLite on boot
        self._restore_from_db()
        self.daily_start_equity = max(self.cash, 1.0)

    def _restore_from_db(self):
        try:
            p = db.load_portfolio()
            if p:
                self.cash = float(p.get("cash_balance", cfg.starting_capital))
                self.peak_equity = float(p.get("peak_equity", cfg.starting_capital))
                self.realized_pnl = float(p.get("realized_pnl", 0.0))
                self.product = p.get("product", "futures")
                self.margin_mode = p.get("margin_mode", "isolated")
                self.leverage = float(p.get("leverage", 3.0))
                cfg.max_risk_per_trade = float(p.get("max_risk_per_trade", cfg.max_risk_per_trade))
                cfg.max_total_exposure = float(p.get("max_total_exposure", cfg.max_total_exposure))
                cfg.max_drawdown = float(p.get("max_drawdown", cfg.max_drawdown))
                cfg.leverage_cap = float(p.get("leverage_cap", cfg.leverage_cap))
                if self.ui_state is not None and "risk" in self.ui_state:
                    self.ui_state["risk"].update(
                        {
                            "maxRiskPerTrade": cfg.max_risk_per_trade,
                            "maxTotalExposure": cfg.max_total_exposure,
                            "maxDrawdown": cfg.max_drawdown,
                            "leverageCap": cfg.leverage_cap,
                            "product": self.product,
                            "marginMode": self.margin_mode,
                            "leverage": self.leverage,
                        }
                    )
            self.positions = db.load_open_positions()
            if self.ui_state is not None:
                self.ui_state["trades"] = db.list_trades(limit=100)
            if self.positions:
                log.info(f"[db] Restored {len(self.positions)} open position(s), cash=${self.cash:,.2f}")
        except Exception as e:
            log.warning(f"[db] Restore skipped: {e}")

    # ── Tier-1 Fail-Closed Safeguards, Kill Switch & Exchange Reconciliation ──

    @staticmethod
    def _tf_seconds(tf: str) -> float:
        mapping = {"1m": 60.0, "3m": 180.0, "5m": 300.0, "15m": 900.0, "30m": 1800.0, "1h": 3600.0, "4h": 14400.0, "1d": 86400.0}
        return mapping.get(tf, 300.0)

    def _rollover_daily_anchor(self, current_equity: float) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self._daily_day:
            self._daily_day = today
            self.daily_start_equity = max(float(current_equity), 1.0)
            self.daily_loss_halted = False

    def check_data_freshness(self, df, timeframe: Optional[str] = None) -> tuple[bool, float, str]:
        """Fail-closed stale-data guard: rejects trading when latest candle is too old."""
        if df is None or len(df) == 0 or "ts" not in df.columns:
            return False, float("inf"), "Missing OHLCV candle data"
        try:
            raw_ts = df["ts"].iloc[-1]
            if hasattr(raw_ts, "timestamp"):
                ts_sec = float(raw_ts.timestamp())
            else:
                v = float(raw_ts)
                ts_sec = v / 1000.0 if v > 1e11 else v
            age_s = max(0.0, time.time() - ts_sec)
        except Exception as e:
            return False, float("inf"), f"Unparseable candle timestamp: {e}"

        tf = timeframe or cfg.timeframe
        max_age = max(self._tf_seconds(tf) * cfg.max_data_staleness_mult, 180.0)
        if age_s > max_age:
            return False, age_s, f"Stale market data ({age_s:.0f}s old > {max_age:.0f}s max for {tf})"
        return True, age_s, "fresh"

    def check_connectivity(self) -> tuple[bool, str]:
        """Fail-closed connectivity guard: blocks new orders when exchange feed is degraded."""
        errs = int(getattr(self.client, "consecutive_errors", 0) or 0)
        if errs >= cfg.max_consecutive_feed_errors:
            last_err = getattr(self.client, "last_error", "exchange unreachable")
            return False, f"Connectivity degraded ({errs} consecutive errors: {last_err})"
        return True, "healthy"

    def check_daily_loss(self, current_equity: float) -> tuple[bool, float]:
        """Max daily loss circuit breaker (auto-resets at 00:00 UTC)."""
        self._rollover_daily_anchor(current_equity)
        base = max(self.daily_start_equity, 1.0)
        loss_pct = max(0.0, (base - float(current_equity)) / base)
        if cfg.max_daily_loss_pct > 0 and loss_pct >= cfg.max_daily_loss_pct:
            if not self.daily_loss_halted:
                self.daily_loss_halted = True
                alerts.fire_alert(
                    "Max Daily Loss Limit Reached",
                    f"Daily loss: -{loss_pct*100:.2f}% (limit: -{cfg.max_daily_loss_pct*100:.1f}%)\n"
                    f"Start equity: ${base:,.2f} | Current: ${current_equity:,.2f}\n"
                    f"New automated entries paused until 00:00 UTC or manual reset.",
                    level="CRITICAL",
                    dedupe_key="daily_loss_halt",
                    min_interval_s=1800,
                )
            return False, loss_pct
        return True, loss_pct

    async def engage_kill_switch(
        self, reason: str = "Manual emergency kill switch", close_all: bool = False
    ) -> dict:
        """Emergency kill switch: immediately block all new orders, cancel resting limits, optionally close all."""
        self.kill_switch_active = True
        self.kill_switch_reason = reason
        self.kill_switch_at = int(time.time() * 1000)
        cancelled_orders = len(self.pending_orders)
        self.pending_orders.clear()

        closed_count = 0
        errors: list[str] = []
        if close_all:
            for sym in list(self.positions.keys()):
                try:
                    t = await self._close(sym, f"kill-switch: {reason}")
                    if t:
                        self._upsert_ui_trade(t)
                    closed_count += 1
                except Exception as e:
                    errors.append(f"{sym}: {e}")

        await self.refresh_portfolio_ui()
        log.error(
            f"[KILL-SWITCH] ENGAGED: {reason} | closed={closed_count} cancelled_limits={cancelled_orders}"
        )
        alerts.fire_alert(
            "EMERGENCY KILL SWITCH ENGAGED",
            f"Reason: {reason}\nClosed positions: {closed_count}\nCancelled limit orders: {cancelled_orders}\n"
            f"All new orders are BLOCKED until manually released.",
            level="CRITICAL",
        )
        return {
            "ok": True,
            "active": True,
            "reason": reason,
            "closedPositions": closed_count,
            "cancelledOrders": cancelled_orders,
            "errors": errors,
            "safeguards": self.safeguards_status(),
        }

    def release_kill_switch(self) -> dict:
        self.kill_switch_active = False
        self.kill_switch_reason = ""
        self.kill_switch_at = None
        log.info("[KILL-SWITCH] Released — trading safeguards resumed.")
        alerts.fire_alert(
            "Kill Switch Released",
            "Emergency halt cleared by operator. Standard risk & safeguard gates active.",
            level="INFO",
        )
        return {"ok": True, "active": False, "safeguards": self.safeguards_status()}

    async def reconcile_with_exchange(self) -> dict:
        """Compare local DB/memory state with exchange truth; flag discrepancies & fail-closed in LIVE mode."""
        now_ms = int(time.time() * 1000)
        self.last_reconcile_ts = now_ms
        self._last_reconcile_mono = time.monotonic()
        issues: list[dict] = []

        if self.paper or not getattr(self.client, "_has_keys", False):
            # Paper mode: reconcile in-memory positions against durable 3NF SQLite WAL
            try:
                db_pos = db.load_open_positions()
                mem_syms = set(self.positions.keys())
                db_syms = set(db_pos.keys())
                for sym in sorted(mem_syms - db_syms):
                    issues.append({"symbol": sym, "type": "missing_in_db", "detail": "In memory but not in DB"})
                for sym in sorted(db_syms - mem_syms):
                    issues.append({"symbol": sym, "type": "orphan_in_db", "detail": "In DB but not in memory"})
                for sym in sorted(mem_syms & db_syms):
                    msz = float(self.positions[sym].get("size", 0))
                    dsz = float(db_pos[sym].get("size", 0))
                    if abs(msz - dsz) > max(msz, dsz, 1e-9) * 0.01:
                        issues.append({"symbol": sym, "type": "size_drift", "detail": f"mem={msz:.6f} vs db={dsz:.6f}"})
            except Exception as e:
                issues.append({"symbol": "*", "type": "db_error", "detail": str(e)})
            mode = "paper_db_audit"
        else:
            # LIVE mode: exchange is the source of truth for positions & fills
            mode = "live_exchange_reconcile"
            try:
                ex_positions = await self.client.fetch_positions()
                ex_map: dict[str, dict] = {}
                for p in ex_positions or []:
                    sym = str(p.get("symbol") or "").split(":")[0]
                    qty = abs(float(p.get("contracts") or p.get("size") or p.get("amount") or 0.0))
                    if sym and qty > 1e-9:
                        side = str(p.get("side") or "").upper()
                        ex_map[sym] = {"side": "LONG" if "LONG" in side or side == "BUY" else "SHORT", "size": qty}

                local_syms = set(self.positions.keys())
                ex_syms = set(ex_map.keys())
                for sym in sorted(ex_syms - local_syms):
                    issues.append({"symbol": sym, "type": "orphan_on_exchange", "detail": f"Open on exchange ({ex_map[sym]}) but missing locally"})
                for sym in sorted(local_syms - ex_syms):
                    issues.append({"symbol": sym, "type": "missing_on_exchange", "detail": "Open locally but absent on exchange (liquidated/manual close?)"})
                for sym in sorted(local_syms & ex_syms):
                    lsz = float(self.positions[sym].get("size", 0))
                    esz = float(ex_map[sym]["size"])
                    if self.positions[sym].get("side") != ex_map[sym]["side"]:
                        issues.append({"symbol": sym, "type": "side_mismatch", "detail": f"local={self.positions[sym]['side']} vs exchange={ex_map[sym]['side']}"})
                    elif abs(lsz - esz) > max(lsz, esz, 1e-9) * 0.05:
                        issues.append({"symbol": sym, "type": "size_mismatch", "detail": f"local={lsz:.6f} vs exchange={esz:.6f}"})
            except Exception as e:
                issues.append({"symbol": "*", "type": "exchange_query_failed", "detail": str(e)})

        self.last_reconcile_issues = issues
        self.reconciliation_ok = len(issues) == 0
        if issues:
            summary = "\n".join(f"- {it['symbol']} [{it['type']}]: {it['detail']}" for it in issues[:6])
            log.warning(f"[reconcile] {len(issues)} discrepancy(ies) detected ({mode}):\n{summary}")
            alerts.fire_alert(
                f"Reconciliation Mismatch ({len(issues)})",
                f"Mode: {mode}\n{summary}",
                level="CRITICAL",
                dedupe_key="reconcile_mismatch",
                min_interval_s=300,
            )
        return {
            "ok": self.reconciliation_ok,
            "mode": mode,
            "ts": now_ms,
            "issues": issues,
        }

    def safeguards_status(self, current_equity: Optional[float] = None) -> dict:
        eq = float(
            current_equity
            if current_equity is not None
            else (self.ui_state or {}).get("portfolio", {}).get("equity", self.cash)
        )
        daily_ok, daily_loss_pct = self.check_daily_loss(eq)
        conn_ok, conn_msg = self.check_connectivity()
        dd = max(0.0, (self.peak_equity - eq) / self.peak_equity) if self.peak_equity else 0.0
        return {
            "killSwitch": {
                "active": self.kill_switch_active,
                "reason": self.kill_switch_reason,
                "engagedAt": self.kill_switch_at,
            },
            "dailyLoss": {
                "ok": daily_ok,
                "lossPct": round(daily_loss_pct, 4),
                "limitPct": cfg.max_daily_loss_pct,
                "startEquity": round(self.daily_start_equity, 2),
                "dayUtc": self._daily_day,
            },
            "drawdown": {
                "ok": dd < cfg.max_drawdown,
                "currentPct": round(dd, 4),
                "limitPct": cfg.max_drawdown,
            },
            "connectivity": {
                "ok": conn_ok,
                "consecutiveErrors": int(getattr(self.client, "consecutive_errors", 0) or 0),
                "detail": conn_msg,
            },
            "reconciliation": {
                "ok": self.reconciliation_ok,
                "lastRunTs": self.last_reconcile_ts,
                "issues": list(self.last_reconcile_issues),
            },
            "exitProtection": {
                "breakevenTriggerR": cfg.breakeven_trigger_r,
                "breakevenFeeBufferPct": cfg.breakeven_fee_buffer_pct,
                "trailingTriggerR": cfg.trailing_trigger_r,
                "trailingStopR": cfg.trailing_stop_r,
                "minFlipConfidence": cfg.min_flip_confidence,
            },
            "alerts": alerts.get_alert_status(),
        }

    def _portfolio_db_payload(self) -> dict:
        return {
            "mode": "paper" if self.paper else "live",
            "product": self.product,
            "margin_mode": self.margin_mode,
            "leverage": self.leverage,
            "cash_balance": self.cash,
            "peak_equity": self.peak_equity,
            "realized_pnl": self.realized_pnl,
            "max_risk_per_trade": cfg.max_risk_per_trade,
            "max_total_exposure": cfg.max_total_exposure,
            "max_drawdown": cfg.max_drawdown,
            "leverage_cap": cfg.leverage_cap,
        }

    def _upsert_ui_trade(self, trade_obj: dict):
        """Update an existing trade row in-place (OPEN -> CLOSED) or prepend if new."""
        if self.ui_state is None or not trade_obj:
            return
        trades = self.ui_state.setdefault("trades", [])
        tid = trade_obj.get("id")
        for idx, existing in enumerate(trades):
            if existing.get("id") == tid:
                trades[idx] = trade_obj
                return
        trades.insert(0, trade_obj)
        self.ui_state["trades"] = trades[:200]

    def _taker_fee_bps(self, product: Optional[str] = None) -> float:
        prod = product or self.product
        return 6.0 if prod == "futures" else 10.0

    def _snapshot_state(self) -> tuple:
        return (
            self.cash,
            self.realized_pnl,
            self.peak_equity,
            {k: dict(v) for k, v in self.positions.items()},
        )

    def _restore_snapshot(self, snap: tuple):
        self.cash, self.realized_pnl, self.peak_equity, self.positions = snap

    def _persist_portfolio(self):
        try:
            db.save_portfolio(self._portfolio_db_payload())
            db.sync_open_positions(self.positions)
        except Exception as e:
            log.debug(f"[db] Persist portfolio failed: {e}")

    def apply_risk_settings(self, risk_cfg: dict):
        """Sync live risk/market settings from UI into cfg, engine, and 3NF DB."""
        if risk_cfg.get("maxRiskPerTrade") is not None:
            cfg.max_risk_per_trade = float(risk_cfg["maxRiskPerTrade"])
        if risk_cfg.get("maxTotalExposure") is not None:
            cfg.max_total_exposure = float(risk_cfg["maxTotalExposure"])
        if risk_cfg.get("maxDrawdown") is not None:
            cfg.max_drawdown = float(risk_cfg["maxDrawdown"])
        if risk_cfg.get("leverageCap") is not None:
            cfg.leverage_cap = float(risk_cfg["leverageCap"])
        if risk_cfg.get("product") in ("spot", "futures"):
            self.product = str(risk_cfg["product"])
        if risk_cfg.get("marginMode") in ("isolated", "cross"):
            self.margin_mode = str(risk_cfg["marginMode"])
        if risk_cfg.get("leverage") is not None:
            self.leverage = max(1.0, min(float(risk_cfg["leverage"]), cfg.leverage_cap))
        self._persist_portfolio()

    # ── Portfolio accounting ──────────────────────────────────────────────────

    async def portfolio_state(self, prices: dict) -> dict:
        """Compute current portfolio metrics from open positions."""
        open_pnl = 0.0
        exposure = 0.0
        for sym, p in self.positions.items():
            px = prices.get(sym, p["entry"])
            mult = 1 if p["side"] == "LONG" else -1
            open_pnl += (px - p["entry"]) * p["size"] * mult
            lev = max(float(p.get("leverage", 1.0)), 1.0) if p.get("product") == "futures" else 1.0
            exposure += (p["size"] * px) / lev

        equity = self.cash + open_pnl
        if equity > self.peak_equity:
            self.peak_equity = equity
        dd = (self.peak_equity - equity) / self.peak_equity if self.peak_equity else 0.0

        return {
            "equity": max(0.0, equity),
            "cash": self.cash,
            "usedMargin": exposure,
            "availableMargin": max(0.0, self.cash - exposure),
            "openPnl": open_pnl,
            "exposure": exposure / equity if equity > 0 else 0.0,
            "drawdown": max(0.0, dd),
            "peak_equity": self.peak_equity,
        }

    async def refresh_portfolio_ui(self, prices_hint: Optional[dict] = None) -> dict:
        """Compute live portfolio snapshot (fetching missing prices) and store in ui_state."""
        prices_now: dict[str, float] = dict(prices_hint or {})
        for sym in list(self.positions.keys()):
            if sym not in prices_now:
                try:
                    t = await self.client.fetch_ticker(sym)
                    if t.get("last", 0) > 0:
                        prices_now[sym] = float(t["last"])
                except Exception:
                    pass

        port_now = await self.portfolio_state(prices_now)
        positions_list = []
        for sym, p in self.positions.items():
            px = prices_now.get(sym, p["entry"])
            mult = 1 if p["side"] == "LONG" else -1
            upnl = (px - p["entry"]) * p["size"] * mult
            positions_list.append(
                {
                    "symbol": sym,
                    "side": p["side"],
                    "size": p["size"],
                    "entryPrice": p["entry"],
                    "stopLoss": p.get("sl", 0.0),
                    "takeProfit": p.get("tp", 0.0),
                    "unrealized": upnl,
                    "openedAt": int(p.get("opened_at", time.time()) * 1000),
                }
            )

        snapshot = {
            "cash": port_now["cash"],
            "usedMargin": port_now["usedMargin"],
            "availableMargin": port_now["availableMargin"],
            "equity": port_now["equity"],
            "exposure": port_now["exposure"],
            "openPnl": port_now["openPnl"],
            "realizedPnl": self.realized_pnl,
            "dayPnl": port_now["openPnl"] + self.realized_pnl,
            "dayPnlPct": (port_now["equity"] - cfg.starting_capital) / cfg.starting_capital,
            "winRate": self._win_rate(),
            "positions": positions_list,
            "pendingOrders": list(self.pending_orders.values()),
            "startedAt": self.started_at,
            "peakEquity": port_now["peak_equity"],
            "drawdown": port_now["drawdown"],
            "cycle": self.cycle,
            "connected": True,
        }
        if self.ui_state is not None:
            self.ui_state["portfolio"] = snapshot
        return snapshot

    # ── Cycle ─────────────────────────────────────────────────────────────────

    async def run_cycle(self):
        self.cycle += 1
        all_decisions = []
        prices_seen: dict[str, float] = {}

        for symbol in list(self.symbols):
            try:
                df = await self.client.fetch_ohlcv(symbol, limit=cfg.lookback_bars)
                if len(df) < 30:
                    log.warning(f"[c{self.cycle}] {symbol}: only {len(df)} bars, skipping")
                    continue

                fresh_ok, data_age_s, fresh_reason = self.check_data_freshness(df, cfg.timeframe)
                if fresh_ok:
                    self.last_candle_ts_by_symbol[symbol] = time.time() - data_age_s
                else:
                    log.warning(f"[c{self.cycle}] {symbol}: {fresh_reason} — fail-closed (blocking new opens)")
                    alerts.fire_alert(
                        f"Stale Market Data ({symbol})",
                        f"{fresh_reason}\nNew automated orders paused until fresh candles arrive.",
                        level="WARNING",
                        dedupe_key=f"stale:{symbol}",
                        min_interval_s=600,
                    )

                price = float(df["close"].iloc[-1])
                prices_seen[symbol] = price
                now_ms = int(time.time() * 1000)

                # 1. Sentiment (web-scraped news + smart lexicon/LLM)
                sent = await sentiment_agent.score(symbol)

                # 2. Technical (RSI, MACD, EMA, Bollinger, ATR, OBV)
                tech = technical_agent.compute(df)

                # 3. ML (Multi-timeframe XGBoost + PyTorch LSTM ensemble with SHAP & layer attribution)
                ml = self.ml.predict(df, timeframe=cfg.timeframe)

                # 4. Portfolio state for risk calculations
                port = await self.portfolio_state(prices_seen)
                atr_val = float(tech["indicators"]["atr"])
                atr_pct = atr_val / price if price > 0 else 0.01
                tentative = (sent["signal"] + tech["signal"] + ml["signal"]) / 3.0

                # 5. Risk gate (Kelly sizing, exposure/DD checks)
                risk = risk_agent.assess(
                    {**port, "price": price},
                    atr_pct,
                    "LONG" if tentative > 0 else "SHORT" if tentative < 0 else "FLAT",
                )

                # 6. Orchestrator (Hybrid Eco Tool-Calling ReAct Agent)
                risk_signal = (1.0 if risk["allowed"] else 0.0) * tentative
                risk_conf = 0.6 if risk["allowed"] else 0.1
                agents_bundle = {
                    "sentiment": sent,
                    "technical": tech,
                    "ml": ml,
                    "risk": {
                        "signal": risk_signal,
                        "confidence": risk_conf,
                        "rationale": risk["rationale"],
                    },
                }
                tool_ctx = {
                    "symbol": symbol,
                    "client": self.client,
                    "atr_pct": atr_pct,
                    "product": self.product,
                    "trades": (self.ui_state or {}).get("trades", []),
                }
                decision = await orchestrator_agent.decide(
                    symbol, agents_bundle, port, self.positions.get(symbol), tool_ctx=tool_ctx
                )

                # Spot long-only guard: never allow naked SHORT in spot mode
                if self.product == "spot" and decision["signal"] == "SHORT":
                    decision = {
                        "signal": "FLAT",
                        "confidence": decision["confidence"],
                        "rationale": f"[Spot long-only] {decision['rationale']}",
                    }

                log.info(
                    f"[c{self.cycle}] {symbol} → {decision['signal']} "
                    f"conf={decision['confidence']:.2f} | {decision['rationale']}"
                )

                sent_label = _score_to_label(sent["signal"])
                tech_label = _score_to_label(tech["signal"])
                ml_label = _score_to_label(ml["signal"], threshold=0.08)
                risk_label = "HOLD" if risk["allowed"] else "FLAT"

                ind = tech["indicators"]
                tech_detail = {
                    "rsi": ind["rsi"],
                    "macdHist": ind["macd_hist"],
                    "emaCross": ind["ema_cross"],
                    "bollPercentB": ind["boll_pct_b"],
                    "atr": ind["atr"],
                    "obvSlope": ind["obv_slope"],
                    "trendScore": ind["trend_score"],
                }

                # Decision record consumed by AgentRoster, OrchestratorDecision, DeliberationLog
                decision_record = {
                    "ts": now_ms,
                    "cycle": self.cycle,
                    "symbol": symbol,
                    "signal": decision["signal"],
                    "confidence": decision["confidence"],
                    "rationale": decision["rationale"],
                    "toolTrace": decision.get("toolTrace", []),
                    "price": price,
                    "agents": {
                        "sentiment": {
                            "signal": sent_label,
                            "score": sent["signal"],
                            "confidence": sent["confidence"],
                            "rationale": sent["rationale"],
                            "ts": now_ms,
                        },
                        "technical": {
                            "signal": tech_label,
                            "score": tech["signal"],
                            "confidence": tech["confidence"],
                            "rationale": tech["rationale"],
                            "detail": tech_detail,
                            "ts": now_ms,
                        },
                        "ml": {
                            "signal": ml_label,
                            "score": ml["signal"],
                            "probUp": ml.get("probUp", 0.5),
                            "expectedReturn": ml.get("expectedReturn", 0.0),
                            "confidence": ml["confidence"],
                            "mode": ml.get("mode", "baseline"),
                            "timeframe": ml.get("timeframe", cfg.timeframe),
                            "timeframeMatched": ml.get("timeframeMatched", False),
                            "explain": ml.get("explain"),
                            "rationale": ml["rationale"],
                            "ts": now_ms,
                        },
                        "risk": {
                            "signal": risk_label,
                            "allowed": risk["allowed"],
                            "confidence": risk_conf,
                            "rationale": risk["rationale"],
                            "ts": now_ms,
                        },
                    },
                }
                all_decisions.append(decision_record)
                try:
                    db.record_decision_cycle(decision_record)
                except Exception as db_err:
                    log.debug(f"[db] record_decision_cycle skipped: {db_err}")

                # Store AgentOutput[] array per symbol (consumed directly by TechnicalPanel)
                if self.ui_state is not None:
                    self.ui_state.setdefault("agents", {})[symbol] = [
                        {
                            "agent": "SENTIMENT",
                            "signal": sent_label,
                            "confidence": sent["confidence"],
                            "detail": {"score": sent["signal"]},
                            "rationale": sent["rationale"],
                            "ts": now_ms,
                        },
                        {
                            "agent": "TECHNICAL",
                            "signal": tech_label,
                            "confidence": tech["confidence"],
                            "detail": tech_detail,
                            "rationale": tech["rationale"],
                            "ts": now_ms,
                        },
                        {
                            "agent": "ML",
                            "signal": ml_label,
                            "confidence": ml["confidence"],
                            "detail": {
                                "probUp": ml.get("probUp", 0.5),
                                "expectedReturn": ml.get("expectedReturn", 0.0),
                                "mode": ml.get("mode", "baseline"),
                            },
                            "rationale": ml["rationale"],
                            "ts": now_ms,
                        },
                        {
                            "agent": "RISK",
                            "signal": risk_label,
                            "confidence": risk_conf,
                            "detail": {"allowed": 1 if risk["allowed"] else 0, "stopDistPct": risk["stop_dist_pct"]},
                            "rationale": risk["rationale"],
                            "ts": now_ms,
                        },
                        {
                            "agent": "ORCHESTRATOR",
                            "signal": decision["signal"],
                            "confidence": decision["confidence"],
                            "detail": {"price": price},
                            "rationale": decision["rationale"],
                            "ts": now_ms,
                        },
                    ]

                # Execute if risk allows (fail-closed guards enforced inside execute())
                if risk["allowed"] or decision["signal"] == "FLAT":
                    coid = f"auto-c{self.cycle}-{symbol.replace('/', '')}-{decision['signal']}"
                    trade = await self.execute(
                        symbol,
                        decision,
                        price,
                        atr_pct,
                        client_order_id=coid,
                        data_age_seconds=data_age_s,
                    )
                    if trade:
                        self._upsert_ui_trade(trade)
                elif decision["signal"] != "FLAT":
                    log.info(f"  skip {symbol} {decision['signal']}: risk gate blocked ({risk['rationale']})")

            except Exception as e:
                log.exception(f"[c{self.cycle}] cycle failed for {symbol}: {e}")

        # Prepend cycle decisions & refresh portfolio snapshot in ui_state
        if self.ui_state is not None:
            try:
                if all_decisions:
                    self.ui_state.setdefault("decisions", [])
                    self.ui_state["decisions"] = all_decisions + self.ui_state["decisions"]
                    self.ui_state["decisions"] = self.ui_state["decisions"][:100]
                await self.refresh_portfolio_ui(prices_seen)
            except Exception as e:
                log.warning(f"ui_state update failed: {e}")

    # ── ACID Order Execution Engine ───────────────────────────────────────────

    @staticmethod
    def _validate_bracket(side: str, ref_price: float, sl: float, tp: float, allow_profit_sl: bool = False):
        if sl < 0 or tp < 0:
            raise ValueError("Stop-loss and take-profit prices must be non-negative.")
        if side == "LONG":
            if not allow_profit_sl and sl > 0 and sl >= ref_price:
                raise ValueError(f"Invalid LONG Stop-Loss (${sl:.4f} must be below entry ${ref_price:.4f}).")
            if tp > 0 and tp <= ref_price:
                raise ValueError(f"Invalid LONG Take-Profit (${tp:.4f} must be above entry ${ref_price:.4f}).")
            if sl > 0 and tp > 0 and sl >= tp:
                raise ValueError(f"Invalid LONG bracket: Stop-Loss (${sl:.4f}) must be below Take-Profit (${tp:.4f}).")
        else:
            if not allow_profit_sl and sl > 0 and sl <= ref_price:
                raise ValueError(f"Invalid SHORT Stop-Loss (${sl:.4f} must be above entry ${ref_price:.4f}).")
            if tp > 0 and tp >= ref_price:
                raise ValueError(f"Invalid SHORT Take-Profit (${tp:.4f} must be below entry ${ref_price:.4f}).")
            if sl > 0 and tp > 0 and sl <= tp:
                raise ValueError(f"Invalid SHORT bracket: Stop-Loss (${sl:.4f}) must be above Take-Profit (${tp:.4f}).")

    def _fill_price(self, ref_price: float, order_side: str, bid: float = 0.0, ask: float = 0.0) -> tuple[float, float]:
        """Compute realistic executable fill price (Ask on buy, Bid on sell) and slippage bps."""
        if order_side == "buy":
            fill = ask if ask > 0 and ask >= ref_price * 0.98 else ref_price * 1.00015
        else:
            fill = bid if bid > 0 and bid <= ref_price * 1.02 else ref_price * 0.99985
        slip_bps = abs((fill - ref_price) / max(ref_price, 1e-9)) * 10_000.0
        return float(fill), round(slip_bps, 2)

    async def execute(
        self,
        symbol: str,
        decision: dict,
        price: float,
        atr_pct: float,
        manual: bool = False,
        notional_usd: Optional[float] = None,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        custom_sl: Optional[float] = None,
        custom_tp: Optional[float] = None,
        client_order_id: Optional[str] = None,
        bid: float = 0.0,
        ask: float = 0.0,
        data_age_seconds: Optional[float] = None,
    ) -> Optional[dict]:
        """ACID order execution: serialized via _tx_lock, idempotent via client_order_id,
        validates margin & brackets, fills with realistic bid/ask + fees, and commits
        atomically to SQLite WAL (with instant in-memory rollback on any DB failure).
        """
        async with self._tx_lock:
            return await self._execute_unlocked(
                symbol=symbol,
                decision=decision,
                price=price,
                atr_pct=atr_pct,
                manual=manual,
                notional_usd=notional_usd,
                order_type=order_type,
                limit_price=limit_price,
                custom_sl=custom_sl,
                custom_tp=custom_tp,
                client_order_id=client_order_id,
                bid=bid,
                ask=ask,
                data_age_seconds=data_age_seconds,
            )

    async def _execute_unlocked(
        self,
        symbol: str,
        decision: dict,
        price: float,
        atr_pct: float,
        manual: bool = False,
        notional_usd: Optional[float] = None,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        custom_sl: Optional[float] = None,
        custom_tp: Optional[float] = None,
        client_order_id: Optional[str] = None,
        bid: float = 0.0,
        ask: float = 0.0,
        data_age_seconds: Optional[float] = None,
    ) -> Optional[dict]:
        sig = str(decision["signal"]).upper()  # "LONG" | "SHORT" | "FLAT"
        coid = (client_order_id or f"ord-{uuid.uuid4().hex[:14]}").strip()

        # 0. Emergency Kill Switch — hard-blocks ALL new orders (automated and manual)
        if self.kill_switch_active and sig != "FLAT":
            msg = f"Emergency Kill Switch is ACTIVE ({self.kill_switch_reason or 'manual halt'}). Release it before opening new orders."
            if manual:
                raise ValueError(msg)
            log.warning(f"  skip {symbol} {sig}: {msg}")
            return None

        # 0b. Fail-closed automated safeguards (Connectivity, Stale Data, Live Reconciliation)
        if not manual and sig != "FLAT":
            conn_ok, conn_reason = self.check_connectivity()
            if not conn_ok:
                log.warning(f"  skip {symbol} {sig}: {conn_reason}")
                return None
            if not self.paper and not self.reconciliation_ok:
                log.warning(f"  skip {symbol} {sig}: LIVE reconciliation mismatch pending — blocking new entries")
                return None
            if data_age_seconds is not None:
                max_age = max(self._tf_seconds(cfg.timeframe) * cfg.max_data_staleness_mult, 180.0)
                if data_age_seconds > max_age:
                    log.warning(f"  skip {symbol} {sig}: stale data ({data_age_seconds:.0f}s > {max_age:.0f}s)")
                    return None

        # 1. Idempotency check BEFORE any side effect
        existing_evt = db.get_order_by_client_id(coid)
        if existing_evt:
            log.info(f"[acid] Idempotent replay for clientOrderId={coid} ({symbol})")
            return {
                "id": existing_evt["trade_id"],
                "symbol": existing_evt["symbol"],
                "side": existing_evt["side"],
                "size": existing_evt["qty"],
                "entryPrice": existing_evt["fill_price"],
                "status": "OPEN" if existing_evt["action"] == "OPEN" else "CLOSED",
                "feeUsd": existing_evt["fee_usd"],
                "idempotentReplay": True,
            }

        pos = self.positions.get(symbol)

        # 2. Spot long-only guard
        if self.product == "spot" and sig == "SHORT":
            if manual:
                raise ValueError("Spot market is long-only; switch Market to Futures in Settings to open SHORT.")
            sig = "FLAT"

        if sig == "FLAT":
            # Automated FLAT means "no new entry right now" — NEVER force-close an open
            # position prematurely in fees/loss; let SL, breakeven, trailing stop, or TP
            # manage the trade (or explicit manual close / high-conviction reversal flip).
            if pos and manual:
                return await self._close_unlocked(symbol, "manual flatten", client_order_id=coid)
            return None

        # 3. Limit order handling (queue if non-marketable; fill immediately if marketable)
        otype = (order_type or "market").lower().strip()
        if otype == "limit":
            if not limit_price or limit_price <= 0:
                raise ValueError("Limit order requires a positive limitPrice.")
            is_marketable = (sig == "LONG" and limit_price >= (ask or price)) or (
                sig == "SHORT" and limit_price <= (bid or price)
            )
            if not is_marketable:
                if custom_sl or custom_tp:
                    self._validate_bracket(sig, float(limit_price), float(custom_sl or 0.0), float(custom_tp or 0.0))
                order_id = f"lmt-{uuid.uuid4().hex[:10]}"
                pending = {
                    "id": order_id,
                    "clientOrderId": coid,
                    "symbol": symbol,
                    "side": sig,
                    "orderType": "limit",
                    "limitPrice": float(limit_price),
                    "notionalUsd": float(notional_usd) if notional_usd else None,
                    "stopLoss": float(custom_sl) if custom_sl else None,
                    "takeProfit": float(custom_tp) if custom_tp else None,
                    "status": "PENDING",
                    "createdAt": int(time.time() * 1000),
                }
                self.pending_orders[order_id] = pending
                log.info(f"[acid] Queued LIMIT {sig} {symbol} @ ${limit_price:.4f} (id={order_id})")
                return pending

        # 4. Flip opposite side atomically first (auto flips require min hold + strong conviction)
        if pos and pos["side"] != sig:
            if not manual:
                held_s = time.time() - float(pos.get("opened_at", 0))
                conf_val = float(decision.get("confidence", 0.0))
                if held_s < cfg.min_hold_seconds or conf_val < cfg.min_flip_confidence:
                    log.debug(
                        f"  hold {symbol} {pos['side']}: weak/early opposite {sig} "
                        f"(conf={conf_val:.2f} < {cfg.min_flip_confidence:.2f}, held={held_s:.0f}s)"
                    )
                    return None
            closed_trade = await self._close_unlocked(
                symbol, f"flip to {sig}", client_order_id=f"{coid}-flip-close"
            )
            if closed_trade:
                self._upsert_ui_trade(closed_trade)
            pos = None

        # Already holding same direction
        if pos and pos["side"] == sig:
            if manual:
                raise ValueError(f"Already holding {sig} position on {symbol}. Close or modify SL/TP instead.")
            return None

        # Automated confidence gate
        if not manual and decision["confidence"] < cfg.min_confidence:
            log.info(
                f"  skip {symbol} {sig}: conf={decision['confidence']:.2f} < min_confidence={cfg.min_confidence:.2f}"
            )
            return None

        if price <= 0:
            raise ValueError(f"Invalid market price ({price}) for {symbol}")

        # 5. Executable bid/ask fill price + timeframe-adaptive stop distance
        order_side = "buy" if sig == "LONG" else "sell"
        fill_px, slip_bps = self._fill_price(price, order_side, bid=bid, ask=ask)

        from shared.config import TIMEFRAME_PROFILES
        tf_prof = TIMEFRAME_PROFILES.get(cfg.timeframe, TIMEFRAME_PROFILES["5m"])
        min_stop_floor = float(tf_prof.get("min_stop_pct", 0.004))
        eff_lev = self.leverage if self.product == "futures" else 1.0
        stop_pct = max(atr_pct * cfg.atr_stop_mult, min_stop_floor)
        if self.product == "futures" and eff_lev > 1.0:
            max_safe_stop = 0.5 / eff_lev
            stop_pct = min(stop_pct, max(0.002, max_safe_stop))
        stop_dist = fill_px * stop_pct

        port = await self.portfolio_state({symbol: fill_px})
        if port["equity"] <= 0:
            raise ValueError("Insufficient account equity.")
        if not manual and port["drawdown"] >= cfg.max_drawdown:
            log.info(f"  skip {symbol} {sig}: drawdown halt ({port['drawdown']*100:.1f}% >= {cfg.max_drawdown*100:.1f}%)")
            alerts.fire_alert(
                "Max Drawdown Halt Triggered",
                f"Drawdown: {port['drawdown']*100:.2f}% (limit {cfg.max_drawdown*100:.1f}%)\nEquity: ${port['equity']:,.2f}",
                level="CRITICAL",
                dedupe_key="drawdown_halt",
                min_interval_s=1800,
            )
            return None

        if not manual:
            daily_ok, daily_loss_pct = self.check_daily_loss(port["equity"])
            if not daily_ok:
                log.warning(
                    f"  skip {symbol} {sig}: daily loss limit reached (-{daily_loss_pct*100:.2f}% >= -{cfg.max_daily_loss_pct*100:.1f}%)"
                )
                return None

        # 6. Position sizing (custom USD notional for manual orders OR Kelly risk sizing)
        avail_margin = port["availableMargin"]
        if manual and notional_usd is not None and notional_usd > 0:
            target_notional = float(notional_usd)
            size = target_notional / fill_px
        else:
            scaled_confidence = max(float(decision["confidence"]), 0.5)
            risk_amt = port["equity"] * cfg.max_risk_per_trade * scaled_confidence
            size = risk_amt / stop_dist if stop_dist > 0 else 0.0
            max_notional = port["equity"] * cfg.max_total_exposure * eff_lev
            if size * fill_px > max_notional:
                size = (max_notional * 0.5) / fill_px

        notional = size * fill_px
        if notional < 10.0:
            if manual:
                raise ValueError("Order notional must be at least $10.")
            return None

        fee_bps = self._taker_fee_bps()
        entry_fee = notional * (fee_bps / 10_000.0)
        req_margin = notional / eff_lev
        if req_margin + entry_fee > avail_margin:
            if manual:
                raise ValueError(
                    f"Insufficient available margin: need ${req_margin + entry_fee:,.2f}, available ${avail_margin:,.2f}."
                )
            # Scale down automated trade cleanly to fit 80% of available margin
            usable_margin = max(0.0, avail_margin * 0.80 - entry_fee)
            if usable_margin * eff_lev < 10.0:
                log.info(f"  skip {symbol} {sig}: insufficient available margin (${avail_margin:.2f})")
                return None
            notional = usable_margin * eff_lev
            size = notional / fill_px
            entry_fee = notional * (fee_bps / 10_000.0)

        # 7. Bracket SL / TP validation (consistency invariant)
        sl = float(custom_sl) if (custom_sl is not None and custom_sl > 0) else (
            fill_px - stop_dist if sig == "LONG" else fill_px + stop_dist
        )
        tp = float(custom_tp) if (custom_tp is not None and custom_tp > 0) else (
            fill_px + stop_dist * cfg.atr_target_mult
            if sig == "LONG"
            else fill_px - stop_dist * cfg.atr_target_mult
        )
        self._validate_bracket(sig, fill_px, sl, tp)

        # 8. Execute on exchange BEFORE mutating local memory (with exchange-side clientOid)
        place_kwargs = {
            "order_type": "market",
            "price": fill_px,
            "product": self.product,
            "leverage": eff_lev,
            "margin_mode": self.margin_mode,
        }
        if hasattr(self.client, "lookup_order_by_client_id"):
            place_kwargs["client_order_id"] = coid
        ex_res = await self.client.place_order(symbol, order_side, size, **place_kwargs)
        ex_order_id = str((ex_res or {}).get("id", f"ex-{uuid.uuid4().hex[:8]}"))

        # 8b. Dead-man's switch: place exchange-native protective SL order in LIVE mode
        exchange_stop_id = ""
        if not self.paper and sl > 0 and hasattr(self.client, "place_protective_stop"):
            sl_res = await self.client.place_protective_stop(
                symbol, sig, size, sl, product=self.product, margin_mode=self.margin_mode
            )
            exchange_stop_id = str((sl_res or {}).get("exchangeStopId") or "")

        # 9. Atomic state transition + single-transaction DB commit with instant rollback on failure
        snap = self._snapshot_state()
        now_s = time.time()
        now_ms = int(now_s * 1000)
        trade_id = uuid.uuid4().hex[:12]

        self.cash -= entry_fee
        self.realized_pnl -= entry_fee
        self.positions[symbol] = {
            "id": trade_id,
            "side": sig,
            "size": size,
            "entry": fill_px,
            "sl": sl,
            "tp": tp,
            "initial_sl": sl,
            "initial_stop_dist": abs(fill_px - sl) if sl > 0 else stop_dist,
            "peak_price": fill_px,
            "sl_stage": "initial",  # "initial" | "breakeven" | "trailing"
            "entry_fee": entry_fee,
            "confidence": float(decision["confidence"]),
            "product": self.product,
            "leverage": eff_lev,
            "opened_at": now_s,
        }
        trade_obj = {
            "id": trade_id,
            "ts": now_ms,
            "openedAt": now_ms,
            "closedAt": None,
            "symbol": symbol,
            "side": sig,
            "size": size,
            "entryPrice": fill_px,
            "exitPrice": None,
            "status": "OPEN",
            "pnl": None,
            "pnlPct": None,
            "feeUsd": round(entry_fee, 4),
            "slippageBps": slip_bps,
            "confidence": float(decision["confidence"]),
            "rationale": decision["rationale"],
            "stopLoss": sl,
            "takeProfit": tp,
            "clientOrderId": coid,
            "exchangeOrderId": ex_order_id,
        }
        order_event = {
            "id": f"evt-{uuid.uuid4().hex[:12]}",
            "clientOrderId": coid,
            "symbol": symbol,
            "action": "OPEN",
            "side": sig,
            "orderType": otype,
            "qty": size,
            "requestedPrice": price,
            "fillPrice": fill_px,
            "feeUsd": entry_fee,
            "slippageBps": slip_bps,
            "exchangeOrderId": ex_order_id,
            "status": "FILLED",
            "reason": str(decision.get("rationale", ""))[:200],
            "createdAt": now_ms,
        }
        try:
            db.commit_trade_atomic(self._portfolio_db_payload(), self.positions, trade_obj, order_event)
        except Exception as e:
            self._restore_snapshot(snap)
            log.error(f"[acid] Rollback OPEN {symbol} after DB commit failure: {e}")
            raise

        log.info(
            f"[acid] OPEN {sig} {symbol} [{self.product} {eff_lev:.0f}x] "
            f"qty={size:.6f} @ ${fill_px:.2f} (fee=${entry_fee:.2f}, slip={slip_bps:.1f}bps) "
            f"SL=${sl:.2f} TP=${tp:.2f} id={trade_id}"
        )
        alerts.fire_alert(
            f"OPEN {sig} {symbol}",
            f"Price : ${fill_px:,.4f} ({self.product} {eff_lev:.0f}x)\n"
            f"Qty   : {size:.6f} (${notional:,.2f})\n"
            f"SL/TP : ${sl:,.4f} / ${tp:,.4f}\n"
            f"Fee   : ${entry_fee:.2f} | Conf: {float(decision['confidence'])*100:.0f}%"
            + (f"\nExchSL: {exchange_stop_id}" if exchange_stop_id else ""),
            level="TRADE",
        )
        return trade_obj

    # Manual trade entry helper for FastAPI server
    async def _execute(
        self,
        symbol: str,
        decision: dict,
        atr: float,
        notional_usd: Optional[float] = None,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        custom_sl: Optional[float] = None,
        custom_tp: Optional[float] = None,
        client_order_id: Optional[str] = None,
    ) -> Optional[dict]:
        ticker = await self.client.fetch_ticker(symbol)
        price = float(ticker.get("last") or 0.0)
        if price <= 0:
            raise ValueError(f"Unable to fetch live price for {symbol}")
        bid = float(ticker.get("bid") or 0.0)
        ask = float(ticker.get("ask") or 0.0)
        atr_pct = atr / price if price > 0 else 0.004
        return await self.execute(
            symbol,
            decision,
            price,
            atr_pct,
            manual=True,
            notional_usd=notional_usd,
            order_type=order_type,
            limit_price=limit_price,
            custom_sl=custom_sl,
            custom_tp=custom_tp,
            client_order_id=client_order_id,
            bid=bid,
            ask=ask,
        )

    async def _close(
        self, symbol: str, reason: str, client_order_id: Optional[str] = None
    ) -> Optional[dict]:
        """ACID close of an open position (serialized via _tx_lock)."""
        async with self._tx_lock:
            return await self._close_unlocked(symbol, reason, client_order_id=client_order_id)

    async def _close_unlocked(
        self, symbol: str, reason: str, client_order_id: Optional[str] = None
    ) -> Optional[dict]:
        coid = (client_order_id or f"cls-{uuid.uuid4().hex[:14]}").strip()
        existing_evt = db.get_order_by_client_id(coid)
        if existing_evt:
            log.info(f"[acid] Idempotent close replay for clientOrderId={coid}")
            return {"id": existing_evt["trade_id"], "symbol": symbol, "status": "CLOSED", "idempotentReplay": True}

        pos = self.positions.get(symbol)
        if not pos:
            return None

        ticker = await self.client.fetch_ticker(symbol)
        ref_px = float(ticker.get("last") or pos["entry"])
        bid = float(ticker.get("bid") or 0.0)
        ask = float(ticker.get("ask") or 0.0)
        close_side = "sell" if pos["side"] == "LONG" else "buy"
        fill_px, slip_bps = self._fill_price(ref_px, close_side, bid=bid, ask=ask)

        # Call exchange BEFORE mutating local positions/cash!
        ex_res = await self.client.place_order(
            symbol,
            close_side,
            pos["size"],
            order_type="market",
            price=fill_px,
            product=pos.get("product", self.product),
            leverage=pos.get("leverage", 1.0),
            margin_mode=self.margin_mode,
        )
        await self.client.close_position(symbol)
        ex_order_id = str((ex_res or {}).get("id", f"ex-{uuid.uuid4().hex[:8]}"))

        snap = self._snapshot_state()
        mult = 1.0 if pos["side"] == "LONG" else -1.0
        gross_pnl = (fill_px - pos["entry"]) * pos["size"] * mult
        exit_notional = fill_px * pos["size"]
        fee_bps = self._taker_fee_bps(pos.get("product", self.product))
        exit_fee = exit_notional * (fee_bps / 10_000.0)
        entry_fee = float(pos.get("entry_fee", 0.0))
        net_trade_pnl = gross_pnl - entry_fee - exit_fee

        # entry_fee was already deducted from cash on OPEN; apply gross_pnl - exit_fee now
        self.cash += gross_pnl - exit_fee
        self.realized_pnl += gross_pnl - exit_fee
        self.positions.pop(symbol, None)

        now_ms = int(time.time() * 1000)
        opened_ms = int(pos.get("opened_at", time.time()) * 1000)
        entry_notional = pos["entry"] * pos["size"]
        trade_id = pos.get("id") or uuid.uuid4().hex[:12]

        trade_obj = {
            "id": trade_id,
            "ts": now_ms,
            "openedAt": opened_ms,
            "closedAt": now_ms,
            "symbol": symbol,
            "side": pos["side"],
            "size": pos["size"],
            "entryPrice": pos["entry"],
            "exitPrice": fill_px,
            "status": "CLOSED",
            "pnl": round(net_trade_pnl, 4),
            "pnlPct": net_trade_pnl / entry_notional if entry_notional > 0 else 0.0,
            "feeUsd": round(entry_fee + exit_fee, 4),
            "slippageBps": slip_bps,
            "confidence": float(pos.get("confidence", 0.5)),
            "stopLoss": pos.get("sl", 0.0),
            "takeProfit": pos.get("tp", 0.0),
            "rationale": reason,
            "clientOrderId": coid,
            "exchangeOrderId": ex_order_id,
        }
        order_event = {
            "id": f"evt-{uuid.uuid4().hex[:12]}",
            "clientOrderId": coid,
            "symbol": symbol,
            "action": "CLOSE",
            "side": pos["side"],
            "orderType": "market",
            "qty": pos["size"],
            "requestedPrice": ref_px,
            "fillPrice": fill_px,
            "feeUsd": exit_fee,
            "slippageBps": slip_bps,
            "exchangeOrderId": ex_order_id,
            "status": "FILLED",
            "reason": reason[:200],
            "createdAt": now_ms,
        }
        try:
            db.commit_trade_atomic(self._portfolio_db_payload(), self.positions, trade_obj, order_event)
        except Exception as e:
            self._restore_snapshot(snap)
            log.error(f"[acid] Rollback CLOSE {symbol} after DB commit failure: {e}")
            raise

        log.info(
            f"[acid] CLOSE {symbol} ({reason}) @ ${fill_px:.2f} "
            f"netPnL=${net_trade_pnl:+.2f} (fees=${entry_fee + exit_fee:.2f}) id={trade_id}"
        )
        alerts.fire_alert(
            f"CLOSE {pos['side']} {symbol} ({reason})",
            f"Entry  : ${pos['entry']:,.4f} -> Exit: ${fill_px:,.4f}\n"
            f"Net PnL: ${net_trade_pnl:+,.2f} ({(trade_obj['pnlPct'] or 0)*100:+.2f}%)\n"
            f"Fees   : ${entry_fee + exit_fee:.2f} | Cash: ${self.cash:,.2f}",
            level="PROFIT" if net_trade_pnl >= 0 else "WARNING",
        )
        return trade_obj

    async def modify_position(
        self, symbol: str, stop_loss: Optional[float] = None, take_profit: Optional[float] = None
    ) -> dict:
        """Atomically update SL/TP on an open position with direction invariant validation."""
        async with self._tx_lock:
            pos = self.positions.get(symbol)
            if not pos:
                raise ValueError(f"No open position on {symbol} to modify.")

            new_sl = float(stop_loss) if stop_loss is not None else float(pos.get("sl", 0.0))
            new_tp = float(take_profit) if take_profit is not None else float(pos.get("tp", 0.0))
            self._validate_bracket(pos["side"], float(pos["entry"]), new_sl, new_tp, allow_profit_sl=True)

            snap = self._snapshot_state()
            pos["sl"] = new_sl
            pos["tp"] = new_tp
            now_ms = int(time.time() * 1000)
            trade_obj = {
                "id": pos["id"],
                "ts": now_ms,
                "openedAt": int(pos.get("opened_at", time.time()) * 1000),
                "closedAt": None,
                "symbol": symbol,
                "side": pos["side"],
                "size": pos["size"],
                "entryPrice": pos["entry"],
                "exitPrice": None,
                "status": "OPEN",
                "pnl": None,
                "pnlPct": None,
                "confidence": float(pos.get("confidence", 0.5)),
                "stopLoss": new_sl,
                "takeProfit": new_tp,
                "rationale": f"Modified SL=${new_sl:.2f} TP=${new_tp:.2f}",
            }
            order_event = {
                "id": f"evt-{uuid.uuid4().hex[:12]}",
                "clientOrderId": f"mod-{uuid.uuid4().hex[:12]}",
                "symbol": symbol,
                "action": "MODIFY",
                "side": pos["side"],
                "orderType": "bracket",
                "qty": pos["size"],
                "requestedPrice": pos["entry"],
                "fillPrice": pos["entry"],
                "feeUsd": 0.0,
                "slippageBps": 0.0,
                "exchangeOrderId": "",
                "status": "MODIFIED",
                "reason": f"SL=${new_sl:.2f} TP=${new_tp:.2f}",
                "createdAt": now_ms,
            }
            try:
                db.commit_trade_atomic(self._portfolio_db_payload(), self.positions, trade_obj, order_event)
            except Exception:
                self._restore_snapshot(snap)
                raise
            self._upsert_ui_trade(trade_obj)
            return dict(pos)

    async def cancel_pending_order(self, order_id: str) -> bool:
        async with self._tx_lock:
            return self.pending_orders.pop(order_id, None) is not None

    # ── Exit & Limit Order monitoring ─────────────────────────────────────────

    async def check_exits(self):
        """Monitor SL/TP exits on open positions AND match resting Limit Orders."""
        changed = False

        # 1. Check resting Limit Orders
        for oid, ord_obj in list(self.pending_orders.items()):
            sym = ord_obj["symbol"]
            try:
                ticker = await self.client.fetch_ticker(sym)
                last = float(ticker.get("last") or 0.0)
                bid = float(ticker.get("bid") or last)
                ask = float(ticker.get("ask") or last)
                lp = float(ord_obj["limitPrice"])
                hit = (ord_obj["side"] == "LONG" and ask > 0 and ask <= lp) or (
                    ord_obj["side"] == "SHORT" and bid > 0 and bid >= lp
                )
                if hit:
                    self.pending_orders.pop(oid, None)
                    trade = await self.execute(
                        sym,
                        {"signal": ord_obj["side"], "confidence": 1.0, "rationale": f"Limit fill @ ${lp:.2f}"},
                        price=lp,
                        atr_pct=0.004,
                        manual=True,
                        notional_usd=ord_obj.get("notionalUsd"),
                        order_type="market",
                        custom_sl=ord_obj.get("stopLoss"),
                        custom_tp=ord_obj.get("takeProfit"),
                        client_order_id=ord_obj.get("clientOrderId"),
                        bid=lp,
                        ask=lp,
                    )
                    if trade:
                        self._upsert_ui_trade(trade)
                        changed = True
            except Exception as e:
                log.warning(f"limit check failed {sym} ({oid}): {e}")

        # 2. Check live price, update Breakeven / Trailing Stop, and trigger SL / TP exits
        for symbol, pos in list(self.positions.items()):
            try:
                ticker = await self.client.fetch_ticker(symbol)
                last_px = float((ticker or {}).get("last") or 0.0)
                if last_px <= 0:
                    df = await self.client.fetch_ohlcv(symbol, limit=2)
                    if len(df) > 0:
                        last_px = float(df["close"].iloc[-1])
                if last_px <= 0:
                    continue

                side = pos["side"]
                entry = float(pos["entry"])
                sl = float(pos.get("sl") or 0.0)
                tp = float(pos.get("tp") or 0.0)

                # Derive initial 1R stop distance (also works cleanly for positions restored from DB)
                init_dist = float(pos.get("initial_stop_dist") or 0.0)
                if init_dist <= 0:
                    if sl > 0 and ((side == "LONG" and sl < entry) or (side == "SHORT" and sl > entry)):
                        init_dist = abs(entry - sl)
                    elif tp > 0 and cfg.atr_target_mult > 0:
                        init_dist = abs(tp - entry) / cfg.atr_target_mult
                    else:
                        init_dist = entry * 0.004
                    pos["initial_stop_dist"] = init_dist

                # Track best favorable market price reached since entry
                prev_peak = float(pos.get("peak_price") or entry)
                peak = max(prev_peak, last_px) if side == "LONG" else min(prev_peak, last_px)
                pos["peak_price"] = peak

                # 2a. Check Take-Profit hit first
                hit_tp = tp > 0 and (
                    (side == "LONG" and last_px >= tp) or (side == "SHORT" and last_px <= tp)
                )
                if hit_tp:
                    trade = await self._close(symbol, "take-profit")
                    if trade:
                        self._upsert_ui_trade(trade)
                        changed = True
                    continue

                # 2b. Profit protection: Breakeven lock + Trailing stop ratchet
                if init_dist > 0 and sl > 0:
                    fav_move = (peak - entry) if side == "LONG" else (entry - peak)
                    fav_r = fav_move / init_dist
                    new_sl = sl
                    new_stage = str(pos.get("sl_stage") or "initial")

                    # Step A: Once trade reaches +breakeven_trigger_r, move SL to entry + round-trip fee buffer
                    if fav_r >= cfg.breakeven_trigger_r:
                        be_px = (
                            entry * (1.0 + cfg.breakeven_fee_buffer_pct)
                            if side == "LONG"
                            else entry * (1.0 - cfg.breakeven_fee_buffer_pct)
                        )
                        if (side == "LONG" and be_px > new_sl and be_px < last_px) or (
                            side == "SHORT" and be_px < new_sl and be_px > last_px
                        ):
                            new_sl = be_px
                            if new_stage == "initial":
                                new_stage = "breakeven"

                    # Step B: Once trade reaches +trailing_trigger_r, trail behind peak by trailing_stop_r * 1R
                    if fav_r >= cfg.trailing_trigger_r:
                        trail_dist = init_dist * cfg.trailing_stop_r
                        trail_px = (peak - trail_dist) if side == "LONG" else (peak + trail_dist)
                        if (side == "LONG" and trail_px > new_sl and trail_px < last_px) or (
                            side == "SHORT" and trail_px < new_sl and trail_px > last_px
                        ):
                            new_sl = trail_px
                            new_stage = "trailing"

                    if abs(new_sl - sl) > max(entry * 1e-6, 1e-9):
                        pos["sl"] = new_sl
                        pos["sl_stage"] = new_stage
                        sl = new_sl
                        changed = True
                        log.info(
                            f"[trail] {symbol} {side} {new_stage.upper()} SL → ${new_sl:.4f} "
                            f"(entry=${entry:.4f}, peak=${peak:.4f}, +{fav_r:.2f}R)"
                        )
                        alerts.fire_alert(
                            f"{new_stage.upper()} SL Locked ({symbol})",
                            f"Side : {side} | Entry: ${entry:,.4f}\n"
                            f"Peak : ${peak:,.4f} (+{fav_r:.2f}R)\n"
                            f"NewSL: ${new_sl:,.4f}",
                            level="INFO",
                            dedupe_key=f"trail:{symbol}:{new_stage}",
                            min_interval_s=120,
                        )
                        try:
                            db.sync_open_positions(self.positions)
                        except Exception as sync_err:
                            log.debug(f"sync_open_positions after trail skipped: {sync_err}")

                # 2c. Check Stop-Loss / Breakeven-Stop / Trailing-Stop hit
                hit_sl = sl > 0 and (
                    (side == "LONG" and last_px <= sl) or (side == "SHORT" and last_px >= sl)
                )
                if hit_sl:
                    stage = str(pos.get("sl_stage") or "initial")
                    if stage == "trailing":
                        reason = "trailing-stop"
                    elif stage == "breakeven" or (side == "LONG" and sl >= entry) or (side == "SHORT" and sl <= entry):
                        reason = "breakeven-stop"
                    else:
                        reason = "stop-loss"
                    trade = await self._close(symbol, reason)
                    if trade:
                        self._upsert_ui_trade(trade)
                        changed = True
            except Exception as e:
                log.warning(f"exit check failed {symbol}: {e}")

        if changed and self.ui_state is not None:
            await self.refresh_portfolio_ui()

    # ── Stats helpers ─────────────────────────────────────────────────────────

    def _win_rate(self) -> float:
        """Compute win rate from closed trade history in ui_state."""
        trades = (self.ui_state or {}).get("trades", [])
        closed = [t for t in trades if t.get("status") == "CLOSED"]
        if not closed:
            return 0.0
        wins = sum(1 for t in closed if (t.get("pnl") or 0) > 0)
        return wins / len(closed)

    # ── Main loop ─────────────────────────────────────────────────────────────

    async def run(self):
        log.info(f"Engine start | paper={self.paper} | product={self.product} | symbols={self.symbols}")
        # Startup reconciliation before resuming decisions (crash-recovery protocol)
        try:
            rec = await self.reconcile_with_exchange()
            log.info(f"[reconcile] Startup check ok={rec['ok']} ({rec['mode']})")
        except Exception as e:
            log.warning(f"[reconcile] Startup check error: {e}")

        alerts.fire_alert(
            "NeuroTrade Engine Started",
            f"Mode: {'PAPER' if self.paper else 'LIVE'} | Product: {self.product}\n"
            f"Timeframe: {cfg.timeframe} | Symbols: {', '.join(self.symbols)}",
            level="INFO",
        )

        backoff = 5
        while True:
            try:
                if (time.monotonic() - self._last_reconcile_mono) >= max(cfg.reconcile_interval_seconds, 15):
                    await self.reconcile_with_exchange()
                if not self.kill_switch_active:
                    await self.run_cycle()
                backoff = 5
                for _ in range(cfg.cycle_seconds // cfg.exit_check_seconds):
                    await self.check_exits()
                    await asyncio.sleep(cfg.exit_check_seconds)
            except asyncio.CancelledError:
                log.info("Engine loop cancelled — shutting down.")
                break
            except Exception as e:
                log.exception(f"Engine loop crashed: {e}. Restarting in {backoff}s...")
                alerts.fire_alert(
                    "Engine Loop Exception (Auto-Recovering)",
                    f"Error: {str(e)[:220]}\nRestarting in {backoff}s...",
                    level="CRITICAL",
                    dedupe_key="engine_crash",
                    min_interval_s=120,
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 120)
        await self.client.close()


if __name__ == "__main__":
    from shared.config import log_startup

    log_startup()

    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BTC/USDT,ETH/USDT,SOL/USDT")
    p.add_argument("--paper", action="store_true")
    p.add_argument("--live", action="store_true")
    args = p.parse_args()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    paper = not args.live
    if args.live:
        log.warning("LIVE TRADING — real funds at risk. Press Ctrl+C to stop.")
    asyncio.run(Engine(symbols, paper).run())
