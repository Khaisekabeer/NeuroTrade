"""Persistent Layman Documentation & User Playbook storage (docs/NEUROTRADE_GUIDE.md)."""
from __future__ import annotations
import os

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ROOT_DIR = os.path.dirname(_BACKEND_DIR)
DOCS_PATH = os.path.join(_ROOT_DIR, "docs", "NEUROTRADE_GUIDE.md")

DEFAULT_LAYMAN_GUIDE = """# NeuroTrade — Complete Plain-English Guide & Playbook

Welcome to **NeuroTrade**. This guide explains every screen, button, AI agent, chart, and safety rule in everyday English — no Wall Street jargon required. You can click **Edit Docs** anytime to add your own trading rules or notes here; everything saves directly to `docs/NEUROTRADE_GUIDE.md`.

---

## 1. What Is NeuroTrade? (In Plain English)

Think of NeuroTrade as a **5-person crypto & portfolio trading desk** running on your computer:
- **Safe by default (`PAPER` mode):** You start with **$100,000 in simulated paper money**. Real market prices stream live from Bitget / Yahoo Finance, but **zero real money is spent** unless you explicitly connect exchange keys and switch to `LIVE`.
- **Two ways to trade:**
  1. **Manual Trading** — Place Market or Limit orders with custom Stop-Loss and Take-Profit from the **Order Ticket** (just like TradingView connected to an exchange).
  2. **Autonomous AI Trading** — Turn on **Auto Running** in the top bar and let the 5 AI agents analyze candles, call live market tools, check risk, and open/close trades automatically.

---

## 2. How to Start & Run the App

Open a terminal inside the `NeuroTrade` folder and run:

- **`npm run dev`** — Starts **both** the Python AI backend (`:8000`) and the web dashboard (`:3000`) in one terminal.
- **`npm run train`** — Trains the `5m` Machine Learning models on fresh Bitget candles.
- **`npm run train:all`** — Trains Machine Learning models for **all 6 timeframes** (`1m` to `1d`).
- **`npm run test:ml`** — Verifies the ML math pipeline passes all checks.

- Open **`http://localhost:3000`** in your browser.
- Press **`Ctrl + C`** in the terminal to stop both servers cleanly.
- If you ever see `EADDRINUSE: port 3000 already in use`, another terminal already has the app running — close the old terminal first.

---

## 3. Trade Workspace & ACID Order Ticket

### What Does "ACID" Execution Mean?
**ACID** is the same banking safety standard used by real financial exchanges so your money and orders never go out of sync:
- **Atomic:** When a trade opens or closes, your cash balance, open position, trade history, and order ledger all update together in **one single database transaction**. If anything fails mid-way, everything rolls back cleanly.
- **Consistent:** Every order checks your **Available Margin**, deducts realistic **Bid/Ask spread + trading fees** (`0.06%` futures / `0.10%` spot), and blocks impossible brackets (like putting a LONG Stop-Loss above your entry price).
- **Isolated:** A strict lock ensures manual clicks, automatic Stop-Loss checks, and AI decisions can never collide or close the same trade twice.
- **Durable:** Every fill is written safely to disk (SQLite WAL + Supabase cloud sync) and assigned a unique `clientOrderId` so double-clicking **Buy / Long** will never create a duplicate order.

### Using the Order Ticket
- **Market vs. Limit:**
  - **Market** fills immediately at the live Ask (for Buy) or Bid (for Sell).
  - **Limit** waits quietly until price reaches your chosen Limit Price, then fills automatically.
- **Order Size (USD):** Type any dollar amount or click **`Auto | 10% | 25% | 50%`**. Leave blank (`Auto`) to use smart Kelly risk sizing.
- **Stop Loss, Breakeven & Trailing Stop:** Leave SL/TP blank for automatic volatility-based (`ATR`) brackets, or enter custom prices. Open trades are automatically protected:
  - At **`+0.85R`** profit, Stop-Loss automatically moves to **breakeven + fee buffer (`+0.18%`)** so winning trades can no longer turn into losses.
  - At **`+1.25R`** profit, a **trailing stop** tracks `0.55 × 1R` behind peak price so moves near TP that reverse still close in net profit (`trailing-stop`).
  - Automated `FLAT` signals **never** prematurely close open positions — brackets manage exits unless a high-conviction opposite reversal (`≥ 62%`) triggers.

---

## 4. The 5 AI Agents & Tool-Calling Brain

Imagine a 5-person investment committee meeting every cycle for each coin:

1. **Sentiment Agent (The News Reader):** Reads live headlines from 8 free crypto news sources (+ optional SearXNG) and scores whether the news mood is Bullish, Bearish, or Neutral.
2. **Technical Agent (The Chart Reader):** Reads price action using **RSI** (overbought/oversold), **MACD** (momentum), **EMA 12/26** (trend direction), **Bollinger Bands** (stretch), and **OBV** (volume flow), normalized by volatility (`ATR`) so it works identically on `1m` scalps and `1d` swings.
3. **Machine Learning Agent (The Pattern Predictor):** Combines two trained models — **XGBoost** (decision trees) and a **2-Layer PyTorch LSTM** (neural network looking at the last 32 candles) — to estimate the probability `P(up)` that the next candle closes higher.
4. **Risk Gate (The Safety Officer):** Never guesses price direction. Its only job is protecting your money — capping max risk per trade (`2%`), max total portfolio exposure (`60%`), and halting trading if account drawdown hits `15%`.
5. **Tool-Using Orchestrator (The Head Trader):** Reviews all 4 specialist reports. When a real trade setup appears, it **actively calls live tools** before saying `LONG`, `SHORT`, or `FLAT`:
   - `check_higher_timeframe` — Zooms out to a bigger chart (e.g., checks `5m` or `15m` trend & chop/ADX before taking a `1m` scalp).
   - `get_orderbook_liquidity` — Checks Bitget's live order book to make sure the bid/ask spread is tight and liquidity is healthy.
   - `check_fee_adjusted_edge` — Confirms the Take-Profit target is at least `2x` larger than round-trip fees + spread.
   - `inspect_recent_trade_memory` — Checks your recent wins/losses on that coin so the bot slows down after a losing streak.
   - `search_breaking_news` — Searches fresh breaking news if volatility suddenly spikes.

You can watch every single **`TOOL`** call, what it found, and how many milliseconds it took inside the **AI Decisions** tab!

---

## 5. AI Token Guard (Keeping Your Gemini Bill Near $0)

In the **AI Consensus** panel on the right, you can switch cost modes with one click:

- **`$0 Local` ($0.00 cloud cost):** Never calls Gemini, DeepSeek, or OpenAI. Runs local sentiment scoring, ML models, technicals, and **local Ollama (`llama3.2`) native tool selection** (degrading cleanly to the deterministic 5-tool chain if Ollama is offline).
- **`Eco` *(Default)*:** Scores news locally for `$0` and skips LLM calls on quiet `FLAT` bars. Uses local Ollama first with automatic **Gemini fallback** on actionable setups — **no 60-call daily cap** (`LLM_DAILY_CALL_BUDGET=0`, unlimited by default).
- **`Full`:** Runs LLM scoring on changed headlines (hash-cached) and every cycle with automatic Ollama → Gemini failover.

> **Tip:** Want free open-source web search across multiple news engines? Run self-hosted **SearXNG** via Docker (`docker run -d -p 8888:8080 searxng/searxng`) and add `SEARXNG_URL=http://localhost:8888` to `backend/.env`.

---

## 6. Timeframes (`1m` to `1d`) & Time-Series Data

Clicking **`1m | 5m | 15m | 1h | 4h | 1d`** in the top ticker bar updates the **entire system at once**:
- **`1m` (Scalping):** Fast 25s checks, tight `0.20%` min stop / `0.44%` target. Very noisy — best for quick scalps and testing.
- **`5m` / `15m` (Intraday):** Balanced speed with cleaner trends and better reward-to-fee ratios.
- **`1h` / `4h` / `1d` (Swing & Portfolio):** Calm, higher-conviction setups with wider stops and minimal noise.

Every candle fetched from Bitget or Yahoo Finance is saved in **strict UTC** inside `backend/data/ohlcv_store.db` with zero duplicates and automatic gap detection (visible under **Time-Series Health** in **ML Lab**).

---

## 7. Reading the ML Lab (Zero-Jargon Guide)

Inside **ML Lab**, nothing is a black box:
- **Multi-Timeframe Model Registry:** Shows which timeframes have trained models saved in `backend/models/saved/{timeframe}/`. Click **`Train`** on any row (or **`Train All TFs`**) to download fresh candles and train on your PC right away.
  - **`XGB Acc / AUC`:** Accuracy on unseen future candles (`> 52%` raw is already meaningful in noisy crypto).
  - **`High-Conf Acc`:** Accuracy when the ensemble has strong conviction (typically `65%–70%+`).
  - **`LSTM MAE (bps)`:** Average size of the neural network's return forecast error (100 bps = 1%).
- **XGBoost Per-Bar TreeSHAP:**
  - **Green bars (+)** = features pushing the AI **bullish (UP)** right now.
  - **Red bars (-)** = features pushing the AI **bearish (DOWN)** right now.
- **PyTorch LSTM 32-Bar Layer Attribution:**
  - **Sequence Window Attention (`Recent 4 / Mid 12 / Early 16`):** Tells you whether the neural network cared most about the last 4 candles or older price action.
  - **`||h||`:** Activation strength of the neural network's memory layer.
  - **`z`:** Predicted return measured in standard deviations (`z > 0` bullish, `z < 0` bearish).

---

## 8. Live News Panel

Click the **News** tab below the chart to view live articles scraped for the selected coin:
- **Click any headline** to open the original source article (CoinDesk, CoinTelegraph, Decrypt, Reddit, etc.) in a new tab.
- Filter by **`All | Bullish | Bearish`** or use the **Search bar** to look up any topic (`ETF`, `Fed`, `hack`, `Solana`).

---

## 9. Portfolio Optimizer & Strategy Studio

- **Portfolio Tab:** 100% live dynamic asset discovery & real-time symbol search across **Global Markets (NSE India, US Stocks, ETFs, Crypto)** and **any Exchange you have added** (Bitget, Binance, Bybit, Zerodha), with live Treasury risk-free yield and dynamic market benchmark resolution. Pick an allocation model:
  - **Max Sharpe:** Best return per unit of risk (stabilized with Ledoit-Wolf shrinkage).
  - **Minimum Variance:** Lowest possible ups and downs (most defensive).
  - **Inverse Volatility:** Gives smaller weights to wild, jumpy assets and larger weights to calmer ones.
  - **HRP (Hierarchical Risk Parity):** Groups similar assets into clusters so you don't accidentally over-bet on correlated assets.
- **Strategies Tab:** Write custom Python entry/exit rules in a safe sandbox (no internet or file access allowed) and backtest them cleanly with trading fees included.

---

## 10. Security, Database & API Keys

- **Local + Cloud Sync:** Runs on local 3NF SQLite automatically and syncs to **Supabase PostgreSQL** whenever `SUPABASE_URL` + `SUPABASE_KEY` are configured in `backend/.env`.
- **Golden Security Rules:**
  1. Only connect **Trade-Only API keys** with **Withdrawals DISABLED**.
  2. **Never** type a 12/24-word crypto wallet seed phrase into any app.
  3. All exchange API keys are encrypted with **Fernet (AES + HMAC)** before being saved.

---

## 11. Quick Glossary

- **LONG:** Buying because you expect price to go **UP**.
- **SHORT:** Selling (Futures only) because you expect price to go **DOWN**.
- **FLAT:** Holding cash — no active trade on that coin.
- **Stop-Loss (SL):** Automatic safety exit if price moves against you.
- **Take-Profit (TP):** Automatic exit that locks in profit when your target hits.
- **Basis Point (`bps`):** `100 bps = 1.00%`, `10 bps = 0.10%`, `1 bp = 0.01%`.
- **ATR:** Average True Range — measures how much a coin normally moves per candle.
- **Margin / Leverage:** With `3x` leverage, `$10,000` of your margin controls a `$30,000` position (3x gains *and* 3x losses).

---

## 12. My Personal Trading Notes & Rules

*(Click **Edit Docs** above to write your own playbook rules, checklist, or lessons learned right here!)*

- [ ] Always test new ideas in **PAPER** mode first.
- [ ] Prefer **`5m` / `15m` / `1h`** timeframes when looking for cleaner trends.
- [ ] Review **AI Decisions** tool traces before increasing position sizes.
"""


def read_docs() -> dict:
    """Read docs/NEUROTRADE_GUIDE.md, creating it with the complete layman guide if missing."""
    os.makedirs(os.path.dirname(DOCS_PATH), exist_ok=True)
    if not os.path.exists(DOCS_PATH):
        with open(DOCS_PATH, "w", encoding="utf-8") as fh:
            fh.write(DEFAULT_LAYMAN_GUIDE)
    with open(DOCS_PATH, "r", encoding="utf-8") as fh:
        content = fh.read()
    mtime = int(os.path.getmtime(DOCS_PATH) * 1000)
    return {
        "content": content,
        "path": "docs/NEUROTRADE_GUIDE.md",
        "updatedAt": mtime,
    }


def write_docs(content: str) -> dict:
    """Persist user-edited Markdown documentation to docs/NEUROTRADE_GUIDE.md."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Documentation content cannot be empty.")
    os.makedirs(os.path.dirname(DOCS_PATH), exist_ok=True)
    with open(DOCS_PATH, "w", encoding="utf-8") as fh:
        fh.write(content)
    mtime = int(os.path.getmtime(DOCS_PATH) * 1000)
    return {
        "ok": True,
        "content": content,
        "path": "docs/NEUROTRADE_GUIDE.md",
        "updatedAt": mtime,
    }


def reset_docs() -> dict:
    """Restore docs/NEUROTRADE_GUIDE.md to the built-in complete layman documentation."""
    return write_docs(DEFAULT_LAYMAN_GUIDE)
