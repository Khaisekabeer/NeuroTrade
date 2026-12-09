"""End-to-end regression tests for ACID Order Execution + Tool-Calling Agentic Orchestrator."""
from __future__ import annotations
import os
import sys
import tempfile

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.config import cfg
import shared.database as db_mod
from services.trade.agents import orchestrator_agent as oa, tools as ag_tools, llm_client as lc
import services.trade.engine as orch_mod


def _run_coro(coro):
    """Step an async coroutine without needing an OS selector socketpair."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class _FakeClient:
    def __init__(self, df: pd.DataFrame, spread_bps: float = 1.5, last_price: float = 3060.0):
        self._df = df
        self.spread_bps = spread_bps
        self.last_price = last_price
        self.orders: list = []

    async def fetch_ohlcv(self, symbol: str, timeframe: str | None = None, limit: int = 120):
        return self._df

    async def fetch_order_book(self, symbol: str, limit: int = 10):
        return {
            "symbol": symbol,
            "bestBid": self.last_price - 0.2,
            "bestAsk": self.last_price + 0.2,
            "spreadBps": self.spread_bps,
            "bidDepthUsd": 250_000.0,
            "askDepthUsd": 180_000.0,
            "imbalance": 0.16,
            "source": "bitget_orderbook",
        }

    async def fetch_ticker(self, symbol: str):
        return {
            "symbol": symbol,
            "last": self.last_price,
            "bid": self.last_price - 0.2,
            "ask": self.last_price + 0.2,
        }

    async def place_order(self, symbol: str, side: str, size: float, **kw):
        self.orders.append((symbol, side, size, kw))
        return {"id": f"ex-order-{len(self.orders)}", "status": "closed"}

    async def close_position(self, symbol: str):
        return {"ok": True}


def main():
    assert len(ag_tools.TOOL_DECLARATIONS) == 5
    assert callable(lc.chat_with_tools)
    # Verify Gemini daily call/token budget defaults are unlimited (0 = no 60-call cap)
    assert cfg.llm_daily_call_budget == 0, f"Expected unlimited default call budget, got {cfg.llm_daily_call_budget}"
    assert cfg.llm_daily_token_budget == 0, f"Expected unlimited default token budget, got {cfg.llm_daily_token_budget}"
    assert lc.is_cloud_budget_exhausted() is False
    # Verify Ollama OpenAI-compatible tool schema conversion
    ollama_tools = lc._to_ollama_tools(ag_tools.TOOL_DECLARATIONS)
    assert len(ollama_tools) == 5 and ollama_tools[0]["type"] == "function"
    assert ollama_tools[0]["function"]["parameters"]["type"] == "object"
    print("[PASS] test_unlimited_budget_and_ollama_tool_schema | 0-cap unlimited + 5 Ollama tool schemas valid")

    # Isolate DB into a temporary SQLite WAL database (no Supabase network calls, no live DB mutation)
    tmp_db_path = os.path.join(tempfile.gettempdir(), "nt_acid_test.db")
    for suffix in ("", "-wal", "-shm"):
        p = tmp_db_path + suffix
        if os.path.exists(p):
            os.remove(p)

    test_db = db_mod.Database(sqlite_path=tmp_db_path, enable_supabase=False)
    test_db.supabase = None
    db_mod.db = test_db
    orch_mod.db = test_db

    idx = pd.date_range("2026-12-09", periods=120, freq="5min", tz="UTC")
    close = 3000.0 + np.linspace(0, 60, 120)
    df_up = pd.DataFrame(
        {
            "ts": idx,
            "open": close - 1.0,
            "high": close + 3.0,
            "low": close - 2.0,
            "close": close,
            "volume": np.full(120, 500.0),
        }
    )

    cfg.timeframe = "1m"
    cfg.llm_cost_mode = "local_only"
    cfg.llm_provider = "none"

    agents_bundle = {
        "technical": {"signal": 0.62, "confidence": 0.84, "rationale": "RSI 69.5 EMAx +4.17"},
        "ml": {"signal": -0.07, "confidence": 0.07, "rationale": "1m noise"},
        "sentiment": {"signal": 0.0, "confidence": 0.20, "rationale": "neutral"},
        "risk": {"signal": 0.18, "confidence": 0.60, "rationale": "ok"},
    }
    portfolio = {"equity": 100_000.0, "exposure": 0.0, "drawdown": 0.0}

    # 1. Local ReAct Tool Chain approves clean breakout with 4 tools traced
    client_ok = _FakeClient(df_up, spread_bps=1.5, last_price=3060.0)
    ctx_ok = {"symbol": "ETH/USDT", "client": client_ok, "atr_pct": 0.0015, "product": "futures", "trades": []}
    dec = _run_coro(oa.decide("ETH/USDT", agents_bundle, portfolio, None, tool_ctx=ctx_ok))
    assert dec["signal"] == "LONG" and dec["confidence"] >= 0.80 and len(dec["toolTrace"]) == 4, dec
    print(f"[PASS] test_local_react_tool_chain | {dec['signal']} conf={dec['confidence']:.0%} tools={[t['tool'] for t in dec['toolTrace']]}")

    # 2. Wide-spread orderbook liquidity tool vetoes dangerous illiquid entry
    ctx_wide = {"symbol": "ETH/USDT", "client": _FakeClient(df_up, spread_bps=40.0), "atr_pct": 0.0015, "product": "futures", "trades": []}
    dec_veto = _run_coro(oa.decide("ETH/USDT", agents_bundle, portfolio, None, tool_ctx=ctx_wide))
    assert dec_veto["signal"] == "FLAT" and "Spread too wide" in dec_veto["rationale"], dec_veto
    print(f"[PASS] test_orderbook_spread_veto | {dec_veto['rationale']}")

    # 3. ACID Consistency: invalid bracket SL/TP & insufficient margin rejected cleanly
    eng = orch_mod.Engine(["ETH/USDT"], paper=True, ui_state={"trades": [], "decisions": [], "agents": {}, "risk": {}})
    eng.client = client_ok
    eng.positions.clear()
    eng.pending_orders.clear()
    eng.cash = 100_000.0
    eng.realized_pnl = 0.0

    try:
        _run_coro(eng.execute("ETH/USDT", dec, 3060.0, 0.0015, manual=True, notional_usd=15000.0, custom_sl=3100.0))
        raise AssertionError("Should have rejected LONG SL > entry")
    except ValueError as ve:
        assert "Stop-Loss" in str(ve)

    try:
        _run_coro(eng.execute("ETH/USDT", dec, 3060.0, 0.0015, manual=True, notional_usd=500_000.0))
        raise AssertionError("Should have rejected insufficient available margin")
    except ValueError as ve:
        assert "Insufficient available margin" in str(ve)
    assert eng.cash == 100_000.0 and len(eng.positions) == 0
    print("[PASS] test_acid_consistency_validation | invalid bracket SL and over-margin rejected cleanly")

    # 4. ACID Atomicity + Idempotency + Exact Fee & Same-ID Lifecycle (OPEN -> MODIFY -> CLOSED)
    t_open = _run_coro(
        eng.execute(
            "ETH/USDT", dec, 3060.0, 0.0015, manual=True, notional_usd=30_000.0,
            client_order_id="acid-open-001", bid=3059.8, ask=3060.2,
        )
    )
    assert t_open is not None and t_open["status"] == "OPEN" and abs(t_open["entryPrice"] - 3060.2) < 1e-6
    assert abs(t_open["feeUsd"] - (30_000.0 * 6.0 / 10_000.0)) < 0.05
    cash_after_open = eng.cash
    orders_before_replay = len(client_ok.orders)

    # Idempotent replay of exact same client_order_id MUST NOT place a 2nd order or change cash!
    t_replay = _run_coro(
        eng.execute(
            "ETH/USDT", dec, 3060.0, 0.0015, manual=True, notional_usd=30_000.0,
            client_order_id="acid-open-001", bid=3059.8, ask=3060.2,
        )
    )
    assert t_replay.get("idempotentReplay") is True
    assert len(client_ok.orders) == orders_before_replay
    assert eng.cash == cash_after_open
    print("[PASS] test_acid_idempotency | duplicate clientOrderId replayed with 0 extra fills")

    # Atomic Modify SL/TP
    mod_pos = _run_coro(eng.modify_position("ETH/USDT", stop_loss=3045.0, take_profit=3090.0))
    assert mod_pos["sl"] == 3045.0 and mod_pos["tp"] == 3090.0
    print("[PASS] test_atomic_modify_bracket | SL=3045.0 TP=3090.0 updated atomically")

    # Close at higher price -> same trade_id transitions OPEN -> CLOSED with exact net PnL after fees!
    client_ok.last_price = 3080.2  # bid = 3080.0
    t_close = _run_coro(eng._close("ETH/USDT", "take-profit", client_order_id="acid-close-001"))
    assert t_close["id"] == t_open["id"] and t_close["status"] == "CLOSED"
    assert abs(t_close["exitPrice"] - 3080.0) < 1e-6
    expected_gross = (3080.0 - 3060.2) * t_open["size"]
    assert abs(t_close["pnl"] - (expected_gross - t_close["feeUsd"])) < 0.05
    assert abs(eng.cash - (100_000.0 + t_close["pnl"])) < 0.05
    db_trades = test_db.list_trades(limit=20)
    db_events = test_db.list_order_events(limit=20)
    assert len(db_trades) == 1 and db_trades[0]["status"] == "CLOSED"
    assert len(db_events) == 3  # OPEN + MODIFY + CLOSE
    print(f"[PASS] test_acid_same_id_lifecycle | 1 trade row (OPEN->CLOSED), 3 ledger events, exact cash=${eng.cash:,.2f}")

    # 5. ACID Crash-Rollback test: simulate DB commit exception -> memory MUST roll back!
    real_commit = test_db.commit_trade_atomic
    def _boom(*a, **kw):
        raise RuntimeError("Simulated disk failure during commit")
    test_db.commit_trade_atomic = _boom
    cash_pre_crash = eng.cash
    try:
        _run_coro(eng.execute("ETH/USDT", dec, 3060.0, 0.0015, manual=True, notional_usd=10_000.0, client_order_id="acid-crash-001"))
        raise AssertionError("Should have raised simulated commit failure")
    except RuntimeError as re_err:
        assert "Simulated disk failure" in str(re_err)
    finally:
        test_db.commit_trade_atomic = real_commit
    assert eng.cash == cash_pre_crash and len(eng.positions) == 0
    print("[PASS] test_acid_crash_rollback | memory cash & positions rolled back cleanly on DB failure")

    # 6. Limit Order Queue + Automatic Match via check_exits()
    client_ok.last_price = 3060.0
    lmt = _run_coro(
        eng.execute(
            "ETH/USDT", dec, 3060.0, 0.0015, manual=True,
            order_type="limit", limit_price=3040.0, notional_usd=15_000.0,
            client_order_id="acid-limit-001", bid=3059.8, ask=3060.2,
        )
    )
    assert lmt["status"] == "PENDING" and len(eng.pending_orders) == 1 and len(eng.positions) == 0
    # Market drops to 3039.5 -> check_exits() fills limit order atomically!
    client_ok.last_price = 3039.5
    _run_coro(eng.check_exits())
    assert len(eng.pending_orders) == 0 and "ETH/USDT" in eng.positions
    print(f"[PASS] test_limit_order_queue_and_fill | queued @ $3040 -> filled atomically @ ${eng.positions['ETH/USDT']['entry']:.2f}")

    # 7. Automated FLAT MUST NOT prematurely close an open position (fixes orchestrator-flatten fee bleed!)
    eng.positions["ETH/USDT"]["opened_at"] = 1.0  # well past min_hold_seconds
    flat_res = _run_coro(
        eng.execute(
            "ETH/USDT",
            {"signal": "FLAT", "confidence": 0.25, "rationale": "quiet bar"},
            3042.0,
            0.004,
            manual=False,
            client_order_id="acid-flat-hold-001",
        )
    )
    assert flat_res is None and "ETH/USDT" in eng.positions, "Automated FLAT must keep open position!"
    # Weak opposite signal (< min_flip_confidence) must also NOT whipsaw-flip
    weak_flip = _run_coro(
        eng.execute(
            "ETH/USDT",
            {"signal": "SHORT", "confidence": 0.45, "rationale": "mild dip"},
            3041.0,
            0.004,
            manual=False,
            client_order_id="acid-weak-flip-001",
        )
    )
    assert weak_flip is None and eng.positions["ETH/USDT"]["side"] == "LONG"
    print("[PASS] test_no_premature_flat_or_weak_flip | open LONG preserved on FLAT & weak opposite signal")

    # 8. Breakeven Lock + Trailing Stop protects trades that approach TP and reverse!
    pos = eng.positions["ETH/USDT"]
    entry_px = pos["entry"]           # ~3040.0
    orig_sl = pos["sl"]
    init_dist = pos["initial_stop_dist"]
    tp_px = pos["tp"]
    assert orig_sl < entry_px < tp_px

    # Move +0.95R -> SL locks above entry (breakeven + fee buffer)
    client_ok.last_price = entry_px + init_dist * 0.95
    _run_coro(eng.check_exits())
    assert "ETH/USDT" in eng.positions
    be_sl = eng.positions["ETH/USDT"]["sl"]
    assert be_sl > entry_px and eng.positions["ETH/USDT"]["sl_stage"] == "breakeven", (be_sl, entry_px)

    # Move +1.85R (just short of 2.2R TP!) -> Trailing stop ratchets well above breakeven
    peak_px = entry_px + init_dist * 1.85
    client_ok.last_price = peak_px
    _run_coro(eng.check_exits())
    assert "ETH/USDT" in eng.positions
    trail_sl = eng.positions["ETH/USDT"]["sl"]
    assert trail_sl > be_sl and eng.positions["ETH/USDT"]["sl_stage"] == "trailing", (trail_sl, be_sl)

    # Now price reverses sharply below trail_sl (would have hit original SL in loss before!)
    client_ok.last_price = trail_sl - 0.5
    _run_coro(eng.check_exits())
    assert "ETH/USDT" not in eng.positions, "Trailing stop should have closed position"
    latest_closed = [t for t in eng.ui_state["trades"] if t.get("status") == "CLOSED"][0]
    assert latest_closed["rationale"] == "trailing-stop", latest_closed
    assert latest_closed["pnl"] > 0, f"Expected positive net PnL from trailing stop, got {latest_closed['pnl']}"
    print(
        f"[PASS] test_breakeven_and_trailing_stop | entry=${entry_px:.2f} -> peak=${peak_px:.2f} "
        f"-> trailed SL=${trail_sl:.2f} -> closed NET PROFIT ${latest_closed['pnl']:+.2f} ({latest_closed['rationale']})"
    )

    # 9. Tier-1 Fail-Closed Safeguards: Stale Data, Connectivity, Daily Loss, Kill Switch, Reconciliation & Telegram HTML
    from shared import alerts as alert_mod
    html_msg = alert_mod.format_telegram_html("Test <Alert>", "PnL: +$120 & safe", level="PROFIT")
    assert "&lt;Alert&gt;" in html_msg and "&amp;" in html_msg

    # 9a. Stale-data guard blocks automated open
    stale_res = _run_coro(
        eng.execute("ETH/USDT", dec, 3060.0, 0.002, manual=False, client_order_id="tier1-stale-1", data_age_seconds=9999.0)
    )
    assert stale_res is None and "ETH/USDT" not in eng.positions

    # 9b. Connectivity guard blocks automated open when consecutive errors >= threshold
    client_ok.consecutive_errors = 5
    client_ok.last_error = "simulated timeout"
    conn_res = _run_coro(
        eng.execute("ETH/USDT", dec, 3060.0, 0.002, manual=False, client_order_id="tier1-conn-1")
    )
    assert conn_res is None and "ETH/USDT" not in eng.positions
    client_ok.consecutive_errors = 0

    # 9c. Max daily loss circuit breaker blocks automated open
    eng.daily_start_equity = 120_000.0  # current cash ~100k -> >16% daily loss (>5% limit)
    daily_res = _run_coro(
        eng.execute("ETH/USDT", dec, 3060.0, 0.002, manual=False, client_order_id="tier1-daily-1")
    )
    assert daily_res is None and eng.daily_loss_halted is True
    eng.daily_start_equity = eng.cash
    eng.daily_loss_halted = False

    # 9d. Emergency Kill Switch blocks manual & auto opens and flattens open positions when close_all=True
    client_ok.last_price = 3060.0
    _run_coro(eng.execute("ETH/USDT", dec, 3060.0, 0.002, manual=True, notional_usd=10_000.0, client_order_id="tier1-ks-open"))
    assert "ETH/USDT" in eng.positions
    ks_out = _run_coro(eng.engage_kill_switch(reason="test halt", close_all=True))
    assert ks_out["active"] is True and ks_out["closedPositions"] == 1 and "ETH/USDT" not in eng.positions
    try:
        _run_coro(eng.execute("ETH/USDT", dec, 3060.0, 0.002, manual=True, notional_usd=5_000.0, client_order_id="tier1-ks-blocked"))
        raise AssertionError("Kill switch should block manual open!")
    except ValueError as ve:
        assert "Kill Switch" in str(ve)
    eng.release_kill_switch()
    assert eng.kill_switch_active is False

    # 9e. Reconciliation detects clean sync and catches memory/DB divergence
    rec_clean = _run_coro(eng.reconcile_with_exchange())
    assert rec_clean["ok"] is True and len(rec_clean["issues"]) == 0
    eng.positions["PHANTOM/USDT"] = {"id": "ph1", "side": "LONG", "size": 1.0, "entry": 100.0}
    rec_bad = _run_coro(eng.reconcile_with_exchange())
    assert rec_bad["ok"] is False and rec_bad["issues"][0]["type"] == "missing_in_db"
    eng.positions.pop("PHANTOM/USDT", None)
    print("[PASS] test_tier1_safeguards | stale-data, connectivity, daily-loss, kill-switch, reconciliation & Telegram OK")

    # Cleanup temp DB
    for suffix in ("", "-wal", "-shm"):
        p = tmp_db_path + suffix
        if os.path.exists(p):
            os.remove(p)

    print("ALL ACID EXECUTION & AGENTIC TOOL-CALLING TESTS PASSED!")


if __name__ == "__main__":
    main()
