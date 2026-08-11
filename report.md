# NeuroTrade-1 Architecture & Implementation Whitepaper

This document serves as a comprehensive guide to the NeuroTrade-1 algorithmic trading system. It explains every aspect of the architecture, the mathematical formulas used for trading, the machine learning models, and maps these concepts directly to the files in the codebase where they are implemented.

---

## 1. System Overview & Tech Stack

NeuroTrade-1 is a full-stack, multi-agent AI trading bot. It is designed to run locally on your machine, utilizing local LLMs to avoid API costs and preserve privacy.

* **Frontend:** Next.js (React), Tailwind CSS, Framer Motion. Runs on Port 3000.
* **Backend:** Python (FastAPI), asyncio. Runs on Port 8000.
* **Database:** Prisma ORM with a local SQLite file (`frontend/prisma/db/custom.db`).
* **Machine Learning:** PyTorch (LSTM) and XGBoost.
* **Large Language Models (LLM):** Ollama (defaulting to `llama3.2`).
* **Exchange:** Bitget (supports both Paper Trading and Live Execution).

### 🚀 How to Start the System
* **File:** `start.ps1`
* **How it works:** This PowerShell script is the master launcher. It automatically verifies your Node.js and Python environments, checks if Ollama is running on port 11434, initializes the Prisma SQLite database, boots the FastAPI backend, and finally starts the Next.js frontend. It also automatically triggers an API call to start the trading engine immediately on boot.

---

## 2. The Multi-Agent Trading Engine

Instead of relying on a single algorithm, NeuroTrade uses a "Committee" of agents. Every 5 seconds, the engine loops through the active symbols (e.g., BTC/USDT) and polls 5 different agents. 

### 📰 A. Sentiment Agent
* **File:** `backend/agents/sentiment_agent.py`
* **How it works:** The agent scrapes the internet for live news. It fetches RSS feeds and JSON APIs from 8 different sources (CoinDesk, CryptoCompare, Reddit, Yahoo Finance, etc.). 
* **The Math:** It passes all headlines through a custom "Smart Lexicon" containing weights for bullish and bearish words. It calculates an average sentiment score bounded between `-1.0` (Bearish) and `+1.0` (Bullish).
* **LLM Hook:** It formats the top 10 most relevant headlines into a string to be passed to the Orchestrator.

### 📈 B. Technical Agent
* **File:** `backend/agents/technical_agent.py`
* **How it works:** It uses the `ta` library to compute standard technical indicators on the last 100 closed candlesticks.
* **The Math:** It calculates RSI (momentum), MACD (trend), EMA Crossovers, and Bollinger Bands (mean reversion). Each indicator votes `-1`, `0`, or `+1`. The final output is the normalized sum of these votes.

### 🧠 C. Machine Learning Agent
* **File:** `backend/agents/ml_agent.py`
* **How it works:** It runs a dual-model ensemble.
  1. **XGBoost:** Takes a snapshot of 9 current indicators and predicts the raw probability of the next candle going up (e.g., 65%).
  2. **PyTorch LSTM:** A neural network that looks at the sequence of the last 32 candles. It predicts the *percentage return* of the next candle, which is scaled into a probability using a `tanh` function.
* **The Math:** The final signal is a weighted average: `(0.55 * XGBoost) + (0.45 * LSTM)`. The result is transformed from a `0 to 1` probability into a `-1.0 to 1.0` trading signal.
* **Training:** You can retrain these models at any time by running `python train.py --symbol BTC/USDT --epochs 200` in the backend folder.

### 🛡️ D. Risk Agent (The Gatekeeper)
* **File:** `backend/agents/risk_agent.py`
* **How it works:** This agent does not predict price. It monitors your total portfolio health.
* **The Math:** If your total open exposure exceeds the limit (e.g., 60% of equity), or if your total drawdown exceeds your pain threshold (e.g., 15%), it returns `allowed: False`. The Orchestrator is strictly forbidden from opening new trades if the Risk agent vetoes it.

---

## 3. The Orchestrator (The Final Decision)

* **File:** `backend/orchestrator.py`
* **How it works:** The Orchestrator is the central brain of the application. It runs an `asyncio` loop that ticks continuously.
* **LLM Integration:** If Ollama is running, the Orchestrator takes the output of the Sentiment, Technical, and ML agents, combines it with the live news headlines, and sends a prompt to `llama3.2`. The prompt asks the AI to act as a Senior Quantitative Trader and return a JSON object with a final decision (`LONG`, `SHORT`, or `FLAT`).
* **Fallback Mode:** If the LLM is offline or times out, the Orchestrator uses a deterministic "Weighted Vote" fallback: `(0.35 * Sentiment) + (0.40 * Technical) + (0.25 * ML)`.

---

## 4. Execution, Sizing, and Stops

Once the Orchestrator decides to go `LONG` or `SHORT`, the execution pipeline in `orchestrator.py` takes over.

### A. Dynamic Stop Loss & Take Profit
Stops are not fixed percentages (like 2%); they adapt to current market volatility using **ATR (Average True Range)**.
* **Code:** `atr = df['high'].max() - df['low'].min()` (simplified over rolling window).
* **Stop Loss (SL):** Placed exactly `1.5 × ATR` away from the entry price.
* **Take Profit (TP):** Placed exactly `2.0 × ATR` away from the entry price (ensuring a 1:1.33 Risk/Reward ratio).

### B. Volatility-Adjusted Position Sizing
The bot uses a Kelly-criterion inspired approach. It calculates how many coins to buy so that if the Stop Loss is hit, you only lose exactly `2%` of your total account equity.
* **Code Implementation:** 
  ```python
  max_loss_usd = equity * risk_pct (e.g., $100,000 * 0.02 = $2,000)
  sl_dist = abs(entry_price - stop_loss)
  size = max_loss_usd / sl_dist
  ```

### C. Live vs Paper Trading
* **File:** `backend/exchange/bitget_client.py`
* **How it works:** If `mode == 'paper'`, the system records the entry price in memory and tracks the P&L using real-time Yahoo Finance data. If `mode == 'live'`, it uses the `ccxt` library to cryptographically sign the API request and send a real market order to the Bitget exchange.

---

## 5. Frontend & Data Binding

* **File:** `frontend/src/components/dashboard/hydrator.tsx`
* **How it works:** The Next.js frontend is completely decoupled from the Python trading engine. The `DashboardHydrator` acts as an invisible component that polls the Python backend (via `http://127.0.0.1:8000`) for updates.
* **API Proxy:** Because browsers block CORS requests, all API calls from the React components go to Next.js API routes (e.g., `frontend/src/app/api/news/route.ts`), which proxy the request securely to the Python backend.
* **Database:** When trades are opened, closed, or when the Orchestrator makes a decision, the frontend saves this data to the local SQLite database via Prisma (`custom.db`). You can view this data at any time by running `npx prisma studio` in the frontend folder.
