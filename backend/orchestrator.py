"""Main orchestrator loop — the live trading engine.

Runs the 5-agent cycle every `cycle_seconds`, monitors exits every
`exit_check_seconds`, and executes orders on Bitget (paper or live).

Usage:
  python orchestrator.py --symbols BTC/USDT,ETH/USDT --paper
  python orchestrator.py --symbols BTC/USDT --live   # REAL MONEY — caution!
"""
from __future__ import annotations
import argparse
import asyncio
import logging
import time
from typing import Optional

from config import cfg
from exchange.bitget_client import BitgetClient
from agents import sentiment_agent, technical_agent, ml_agent, risk_agent, orchestrator_agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("orchestrator")


class Engine:
    def __init__(self, symbols: list[str], paper: bool, ui_state: Optional[dict] = None):
        self.symbols    = symbols
        self.paper      = paper
        self.client     = BitgetClient(paper=paper)
        self.ml         = ml_agent.MLAgent()
        self.cash       = cfg.starting_capital
        self.positions: dict[str, dict] = {}
        self.peak_equity  = cfg.starting_capital
        self.realized_pnl = 0.0
        self.cycle        = 0
        # Reference to the FastAPI server's ui_state dict (populated each cycle)
        self.ui_state: dict = ui_state if ui_state is not None else {}

    # ── Portfolio accounting ──────────────────────────────────────────────────

    async def portfolio_state(self, prices: dict) -> dict:
        """Compute current portfolio metrics from in-memory positions."""
        open_pnl = 0.0
        exposure = 0.0
        for sym, p in self.positions.items():
            px = prices.get(sym, p["entry"])
            mult = 1 if p["side"] == "LONG" else -1
            open_pnl += (px - p["entry"]) * p["size"] * mult
            exposure  += p["size"] * px

        equity = self.cash + open_pnl
        if equity > self.peak_equity:
            self.peak_equity = equity
        dd = (self.peak_equity - equity) / self.peak_equity if self.peak_equity else 0.0

        return {
            "equity":     max(0.0, equity),
            "cash":       self.cash,
            "openPnl":    open_pnl,
            "exposure":   exposure / equity if equity > 0 else 0.0,
            "drawdown":   dd,
            "peak_equity": self.peak_equity,
        }

    # ── Cycle ─────────────────────────────────────────────────────────────────

    async def run_cycle(self):
        self.cycle += 1
        all_decisions = []

        for symbol in self.symbols:
            try:
                df = await self.client.fetch_ohlcv(symbol, limit=cfg.lookback_bars)
                if len(df) < 30:
                    log.warning(f"[c{self.cycle}] {symbol}: only {len(df)} bars, skipping")
                    continue

                price = float(df["close"].iloc[-1])
                prices = {symbol: price}

                # 1. Sentiment (web-scraped news + smart lexicon/LLM)
                sent = await sentiment_agent.score(symbol)

                # 2. Technical (RSI, MACD, EMA, Bollinger, ATR, OBV)
                tech = technical_agent.compute(df)

                # 3. ML (LSTM + XGBoost ensemble)
                ml = self.ml.predict(df)

                # 4. Portfolio state for risk calculations
                port = await self.portfolio_state(prices)
                atr_pct = tech["indicators"]["atr"] / price if price > 0 else 0.01
                tentative = (sent["signal"] + tech["signal"] + ml["signal"]) / 3

                # 5. Risk gate (Kelly sizing, exposure/DD checks)
                risk = risk_agent.assess(
                    {**port, "price": price},
                    atr_pct,
                    "LONG" if tentative > 0 else "SHORT" if tentative < 0 else "FLAT",
                )

                # 6. Orchestrator (weighted vote or LLM meta-decision)
                risk_signal = (1 if risk["allowed"] else 0) * tentative
                agents_bundle = {
                    "sentiment": sent,
                    "technical": tech,
                    "ml":        ml,
                    "risk":      {
                        "signal":     risk_signal,
                        "confidence": 0.6 if risk["allowed"] else 0.1,
                        "rationale":  risk["rationale"],
                    },
                }
                decision = await orchestrator_agent.decide(
                    symbol, agents_bundle, port, self.positions.get(symbol)
                )

                log.info(
                    f"[c{self.cycle}] {symbol} → {decision['signal']} "
                    f"conf={decision['confidence']:.2f} | {decision['rationale']}"
                )

                # Push decision record to ui_state
                decision_record = {
                    "ts":        int(time.time() * 1000),
                    "cycle":     self.cycle,
                    "symbol":    symbol,
                    "signal":    decision["signal"],
                    "confidence": decision["confidence"],
                    "rationale": decision["rationale"],
                    "price":     price,
                    "agents":    {
                        "sentiment": {"signal": sent["signal"], "confidence": sent["confidence"], "rationale": sent["rationale"]},
                        "technical": {"signal": tech["signal"], "confidence": tech["confidence"], "rationale": tech["rationale"]},
                        "ml":        {"probUp": ml.get("probUp", 0.5), "confidence": ml["confidence"], "rationale": ml["rationale"]},
                        "risk":      {"allowed": risk["allowed"], "rationale": risk["rationale"]},
                    },
                }
                all_decisions.append(decision_record)

                # Push per-symbol agent state
                if self.ui_state:
                    agent_list = self.ui_state.setdefault("agents", {}).setdefault(symbol, [])
                    agent_list.insert(0, decision_record)
                    self.ui_state["agents"][symbol] = agent_list[:50]

                # Execute
                trade = await self.execute(symbol, decision, price, atr_pct)
                if trade and self.ui_state:
                    self.ui_state.setdefault("trades", []).insert(0, trade)
                    self.ui_state["trades"] = self.ui_state["trades"][:200]

            except Exception as e:
                log.exception(f"[c{self.cycle}] cycle failed for {symbol}: {e}")

        # Update portfolio in ui_state after all symbols processed
        if self.ui_state and self.symbols:
            try:
                prices_now = {}
                for sym in self.symbols:
                    if sym in self.positions:
                        t = await self.client.fetch_ticker(sym)
                        prices_now[sym] = t["last"]
                port_now = await self.portfolio_state(prices_now)

                positions_list = []
                for sym, p in self.positions.items():
                    px = prices_now.get(sym, p["entry"])
                    mult = 1 if p["side"] == "LONG" else -1
                    upnl = (px - p["entry"]) * p["size"] * mult
                    positions_list.append({
                        "symbol":     sym,
                        "side":       p["side"],
                        "size":       p["size"],
                        "entryPrice": p["entry"],
                        "stopLoss":   p.get("sl", 0),
                        "takeProfit": p.get("tp", 0),
                        "unrealized": upnl,
                    })

                self.ui_state["portfolio"] = {
                    "cash":         port_now["cash"],
                    "equity":       port_now["equity"],
                    "exposure":     port_now["exposure"],
                    "openPnl":      port_now["openPnl"],
                    "realizedPnl":  self.realized_pnl,
                    "dayPnl":       port_now["openPnl"] + self.realized_pnl,
                    "dayPnlPct":    (port_now["equity"] - cfg.starting_capital) / cfg.starting_capital,
                    "winRate":      self._win_rate(),
                    "positions":    positions_list,
                }

                # Prepend decisions to ui_state
                if all_decisions:
                    self.ui_state.setdefault("decisions", [])
                    self.ui_state["decisions"] = all_decisions + self.ui_state["decisions"]
                    self.ui_state["decisions"] = self.ui_state["decisions"][:100]

            except Exception as e:
                log.warning(f"ui_state update failed: {e}")

    # ── Order execution ───────────────────────────────────────────────────────

    async def execute(self, symbol: str, decision: dict, price: float, atr_pct: float) -> Optional[dict]:
        """Execute decision: open, hold, or close position."""
        sig = decision["signal"]   # "LONG" | "SHORT" | "FLAT"
        pos = self.positions.get(symbol)

        if sig == "FLAT":
            if pos:
                # Minimum hold period check
                if time.time() - pos.get("opened_at", 0) < cfg.min_hold_seconds:
                    return None
                return await self._close(symbol, "orchestrator flatten")
            return None

        # Flip: if holding opposite side, close first
        if pos and pos["side"] != sig:
            await self._close(symbol, f"flip to {sig}")
            pos = None  # position is now closed

        # Already in correct direction — hold
        if pos and pos["side"] == sig:
            return None

        # Reject low confidence trades
        if decision["confidence"] < cfg.min_confidence:
            return None

        # Open new position
        stop_dist = price * max(atr_pct * cfg.atr_stop_mult, 0.008)
        port = await self.portfolio_state({symbol: price})
        
        # Position sizing floor ensures we don't take microscopic trades
        scaled_confidence = max(decision["confidence"], 0.5)
        risk_amt = port["equity"] * cfg.max_risk_per_trade * scaled_confidence
        size = risk_amt / stop_dist if stop_dist > 0 else 0.0
        if size <= 0:
            return None

        side = "buy" if sig == "LONG" else "sell"
        await self.client.place_order(symbol, side, size)

        sl = price - stop_dist if sig == "LONG" else price + stop_dist
        tp = price + stop_dist * cfg.atr_target_mult if sig == "LONG" else price - stop_dist * cfg.atr_target_mult
        self.positions[symbol] = {
            "side":  sig, "size": size, "entry": price, "sl": sl, "tp": tp, "opened_at": time.time(),
        }
        log.info(
            f"  opened {sig} {symbol} size={size:.6f} @ ${price:.2f} "
            f"SL=${sl:.2f} TP=${tp:.2f}"
        )
        return {
            "ts":        int(time.time() * 1000),
            "symbol":    symbol,
            "side":      sig,
            "size":      size,
            "entryPrice": price,
            "status":    "OPEN",
            "confidence": decision["confidence"],
            "rationale": decision["rationale"],
            "stopLoss":  sl,
            "takeProfit": tp,
        }

    # Alias for FastAPI server manual trade endpoint
    async def _execute(self, symbol: str, decision: dict, atr: float):
        ticker = await self.client.fetch_ticker(symbol)
        price  = ticker["last"]
        atr_pct = atr / price if price > 0 else 0.01
        return await self.execute(symbol, decision, price, atr_pct)

    async def _close(self, symbol: str, reason: str) -> Optional[dict]:
        """Close an open position and update cash correctly."""
        pos = self.positions.pop(symbol, None)
        if not pos:
            return None

        ticker = await self.client.fetch_ticker(symbol)
        px = ticker["last"]
        mult = 1 if pos["side"] == "LONG" else -1
        pnl = (px - pos["entry"]) * pos["size"] * mult

        # ✅ Fixed: cash only changes by PnL (not by full notional)
        # Positions are tracked by notional already in equity calculation
        self.cash += pnl
        self.realized_pnl += pnl

        close_side = "sell" if pos["side"] == "LONG" else "buy"
        await self.client.place_order(symbol, close_side, pos["size"])
        log.info(f"  closed {symbol} ({reason}) pnl=${pnl:.2f}")

        return {
            "ts":        int(time.time() * 1000),
            "symbol":    symbol,
            "side":      pos["side"],
            "size":      pos["size"],
            "entryPrice": pos["entry"],
            "exitPrice": px,
            "status":    "CLOSED",
            "pnl":       pnl,
            "pnlPct":    pnl / (pos["entry"] * pos["size"]) if pos["entry"] * pos["size"] > 0 else 0,
            "rationale": reason,
        }

    # ── Exit monitoring ───────────────────────────────────────────────────────

    async def check_exits(self):
        """Check SL/TP for all open positions."""
        for symbol, pos in list(self.positions.items()):
            try:
                # Fetch recent candles for accurate intra-bar SL/TP checking
                df = await self.client.fetch_ohlcv(symbol, limit=2)
                if len(df) > 0:
                    px_low = df["low"].iloc[-1]
                    px_high = df["high"].iloc[-1]
                else:
                    ticker = await self.client.fetch_ticker(symbol)
                    px_low = px_high = ticker["last"]

                hit_sl = (pos["side"] == "LONG" and px_low <= pos["sl"]) or \
                         (pos["side"] == "SHORT" and px_high >= pos["sl"])
                hit_tp = (pos["side"] == "LONG" and px_high >= pos["tp"]) or \
                         (pos["side"] == "SHORT" and px_low <= pos["tp"])
                if hit_sl:
                    trade = await self._close(symbol, "stop-loss")
                    if trade and self.ui_state:
                        self.ui_state.setdefault("trades", []).insert(0, trade)
                elif hit_tp:
                    trade = await self._close(symbol, "take-profit")
                    if trade and self.ui_state:
                        self.ui_state.setdefault("trades", []).insert(0, trade)
            except Exception as e:
                log.warning(f"exit check failed {symbol}: {e}")

    # ── Stats helpers ─────────────────────────────────────────────────────────

    def _win_rate(self) -> float:
        """Compute win rate from trade history in ui_state."""
        trades = (self.ui_state or {}).get("trades", [])
        closed = [t for t in trades if t.get("status") == "CLOSED"]
        if not closed:
            return 0.0
        wins = sum(1 for t in closed if (t.get("pnl") or 0) > 0)
        return wins / len(closed)

    # ── Main loop ─────────────────────────────────────────────────────────────

    async def run(self):
        log.info(f"Engine start | paper={self.paper} | symbols={self.symbols}")
        backoff = 5
        while True:
            try:
                await self.run_cycle()
                backoff = 5  # reset on success
                for _ in range(cfg.cycle_seconds // cfg.exit_check_seconds):
                    await self.check_exits()
                    await asyncio.sleep(cfg.exit_check_seconds)
            except asyncio.CancelledError:
                log.info("Engine loop cancelled — shutting down.")
                break
            except Exception as e:
                log.exception(f"Engine loop crashed: {e}. Restarting in {backoff}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 120)  # exponential back-off, max 2 min
        await self.client.close()


if __name__ == "__main__":
    from config import log_startup
    log_startup()

    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BTC/USDT,ETH/USDT,SOL/USDT")
    p.add_argument("--paper",   action="store_true")
    p.add_argument("--live",    action="store_true")
    args = p.parse_args()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    paper = not args.live
    if args.live:
        log.warning("⚠️  LIVE TRADING — real funds at risk. Press Ctrl+C to stop.")
    asyncio.run(Engine(symbols, paper).run())
