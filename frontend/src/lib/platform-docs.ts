// Comprehensive structured platform documentation for NeuroTrade (/docs).
// Every section, parameter, endpoint, and behavior reflects the real codebase.

export type CalloutKind = 'info' | 'tip' | 'warning' | 'danger'

export type HttpMethod = 'GET' | 'POST' | 'DELETE' | 'PUT'

export type DocBlock =
  | { type: 'paragraph'; text: string }
  | { type: 'bullets'; items: Array<{ title?: string; text: string }> }
  | { type: 'steps'; items: Array<{ title: string; text: string; code?: string }> }
  | { type: 'callout'; kind: CalloutKind; title: string; text: string }
  | { type: 'code'; language: string; filename?: string; code: string }
  | { type: 'table'; headers: string[]; rows: string[][] }
  | {
      type: 'endpoints'
      items: Array<{
        method: HttpMethod
        path: string
        summary: string
        params?: string
      }>
    }
  | {
      type: 'cards'
      columns?: 2 | 3
      items: Array<{ badge?: string; title: string; text: string }>
    }
  | {
      type: 'flow'
      steps: Array<{ step: string; title: string; detail: string }>
    }

export interface DocSection {
  id: string
  title: string
  blocks: DocBlock[]
}

export interface DocPage {
  id: string
  category: string
  title: string
  description: string
  badge?: string
  readTime: string
  sections: DocSection[]
}

export const DOC_CATEGORIES = [
  'Getting Started',
  'Trading Terminal & Execution',
  'AI & Machine Learning',
  'Portfolio & Strategy Tools',
  'Operations & API',
] as const

export type DocCategory = (typeof DOC_CATEGORIES)[number]

export const DOC_PAGES: DocPage[] = [
  // ───────────────────────────────────────────────────────────────────────────
  // 1. GETTING STARTED
  // ───────────────────────────────────────────────────────────────────────────
  {
    id: 'overview',
    category: 'Getting Started',
    title: 'Platform Overview',
    description:
      'Architecture, core modules, safety model, and how NeuroTrade combines ACID execution, 5 autonomous AI agents, explainable ML, and multi-asset portfolio optimization.',
    badge: 'v2.3',
    readTime: '4 min read',
    sections: [
      {
        id: 'what-is-neurotrade',
        title: 'What Is NeuroTrade?',
        blocks: [
          {
            type: 'paragraph',
            text: 'NeuroTrade is a full-stack autonomous trading, quantitative portfolio optimization, and explainable machine learning platform. It pairs a high-speed Next.js trading terminal with a modular Python FastAPI backend organized into five independent domain microservices.',
          },
          {
            type: 'callout',
            kind: 'tip',
            title: 'Safe by Default (Paper Simulation)',
            text: 'NeuroTrade boots in PAPER_MODE=true with $100,000 simulated equity, live exchange prices, realistic bid/ask fills, and exchange fee accounting. Zero real funds are touched unless you explicitly add API credentials and switch to LIVE mode.',
          },
          {
            type: 'cards',
            columns: 3,
            items: [
              {
                badge: 'Trade',
                title: 'Terminal & ACID Engine',
                text: 'TradingView charts, Market & Limit order ticket, live positions/history blotter, automatic Breakeven + Trailing Stop protection, and transactional SQLite WAL + Supabase persistence.',
              },
              {
                badge: 'AI + ML',
                title: '5-Agent ReAct Brain & ML Lab',
                text: 'Sentiment, Technical, ML (XGBoost + PyTorch LSTM), Risk Gate, and Tool-Calling Orchestrator powered by local Ollama (llama3.2) and Gemini fallback with TreeSHAP & temporal saliency.',
              },
              {
                badge: 'Quant',
                title: 'Portfolio & Strategy Studio',
                text: '100% live dynamic multi-asset optimizer (Max Sharpe, HRP, Min Variance, Inverse Vol) across global equities, NSE India, ETFs, and exchanges, plus an AST-sandboxed Python backtester.',
              },
            ],
          },
        ],
      },
      {
        id: 'microservice-architecture',
        title: 'Domain Microservice Architecture',
        blocks: [
          {
            type: 'paragraph',
            text: 'All backend capabilities live behind a unified FastAPI API Gateway on port 8000 (backend/server.py), while every domain router also exports its own standalone ASGI app for independent horizontal scaling in Docker or Kubernetes.',
          },
          {
            type: 'table',
            headers: ['Service', 'Module', 'Standalone Port', 'Responsibilities'],
            rows: [
              ['API Gateway', 'backend/server.py', ':8000', 'Mounts all 5 domain routers, CORS, background news loop, and engine lifecycle'],
              ['Trade Core', 'services.trade.router', ':8001', 'ACID order execution, Bitget/CCXT market feeds, 5-agent ReAct loop, risk, news & LLM config'],
              ['ML Lab', 'services.ml.router', ':8002', 'Multi-timeframe XGBoost + PyTorch LSTM inference, TreeSHAP, layer attribution & training jobs'],
              ['Portfolio Optimizer', 'services.portfolio.router', ':8003', 'Dynamic live universe discovery, live symbol search, Ledoit-Wolf shrinkage & HRP optimization'],
              ['Strategy Studio', 'services.strategies.router', ':8004', 'AST-sandboxed Python strategy validation, registry CRUD & fee-adjusted backtesting'],
              ['Settings & Ops', 'services.settings.router', ':8005', 'Fernet-encrypted exchange credentials, DB diagnostics, Ollama status & editable playbook'],
            ],
          },
          {
            type: 'flow',
            steps: [
              {
                step: '01',
                title: 'Next.js Terminal (:3000)',
                detail: 'Zustand store hydrated via Next.js API routes (/api/*) with zero direct browser exposure of secrets.',
              },
              {
                step: '02',
                title: 'FastAPI Gateway (:8000)',
                detail: 'Routes requests across Trade, ML, Portfolio, Strategies, and Settings microservices.',
              },
              {
                step: '03',
                title: 'Live Feeds & Local/Cloud AI',
                detail: 'CCXT exchanges (Bitget, Binance, Bybit), global market feeds, local Ollama (:11434), and Gemini API.',
              },
              {
                step: '04',
                title: '3NF ACID Storage',
                detail: 'Local SQLite WAL (11 normalized tables) + OHLCV time-series store + optional Supabase PostgreSQL mirror.',
              },
            ],
          },
        ],
      },
    ],
  },
  {
    id: 'quickstart',
    category: 'Getting Started',
    title: 'Installation & Quick Start',
    description:
      'Get NeuroTrade running locally in under three minutes with one-command startup for both backend and frontend.',
    readTime: '3 min read',
    sections: [
      {
        id: 'prerequisites',
        title: 'Prerequisites',
        blocks: [
          {
            type: 'bullets',
            items: [
              { title: 'Node.js 20+ & npm', text: 'Runs the Next.js 16 dashboard and unified dev launcher.' },
              { title: 'Python 3.11 – 3.13', text: 'Powers the FastAPI microservices, PyTorch LSTM, XGBoost, SciPy, and CCXT.' },
              { title: 'Ollama (Recommended, Free)', text: 'Install from ollama.com and pull llama3.2 for $0 local AI tool-calling with zero cloud API costs.' },
              { title: 'Optional Cloud Keys', text: 'Gemini API key (automatic fallback), Supabase project (cloud DB sync), or Trade-Only exchange API keys.' },
            ],
          },
        ],
      },
      {
        id: 'setup-steps',
        title: 'Step-by-Step Setup',
        blocks: [
          {
            type: 'steps',
            items: [
              {
                title: 'Create Python virtual environment & install backend dependencies',
                text: 'Install all quant, ML, and exchange packages inside backend/.venv so scripts/dev.mjs auto-detects the interpreter.',
                code: 'python -m venv backend/.venv\nbackend/.venv/Scripts/pip install -r backend/requirements.txt',
              },
              {
                title: 'Install frontend dependencies',
                text: 'Install the Next.js dashboard packages inside frontend/.',
                code: 'npm --prefix frontend install',
              },
              {
                title: 'Configure backend/.env',
                text: 'Copy backend/.env.example to backend/.env. Paper trading and live public market feeds work immediately without exchange API keys.',
                code: 'cp backend/.env.example backend/.env',
              },
              {
                title: 'Pull local Ollama model (optional but recommended)',
                text: 'Download llama3.2 (2 GB) for fast local native tool calling.',
                code: 'ollama pull llama3.2',
              },
              {
                title: 'Start the entire platform with one command',
                text: 'Launches the Python FastAPI core on :8000 and the Next.js dashboard on :3000 simultaneously.',
                code: 'npm run dev',
              },
            ],
          },
        ],
      },
      {
        id: 'npm-scripts',
        title: 'Available CLI Commands',
        blocks: [
          {
            type: 'table',
            headers: ['Command', 'What It Runs'],
            rows: [
              ['npm run dev', 'Starts both Python API Gateway (:8000) and Next.js Frontend (:3000) via scripts/dev.mjs'],
              ['npm run dev:backend', 'Starts only the Python FastAPI backend (:8000)'],
              ['npm run dev:frontend', 'Starts only the Next.js development server (:3000)'],
              ['npm run train', 'Trains the 5m XGBoost + PyTorch LSTM ensemble on 3,000 historical bars'],
              ['npm run train:all', 'Trains models across all 6 timeframes (1m, 5m, 15m, 1h, 4h, 1d)'],
              ['npm run test:ml', 'Runs leak-free ML feature/training pipeline tests'],
              ['npm run test:acid', 'Runs ACID order execution, exit-protection, and agent tool-calling regression tests'],
              ['npm run build', 'Runs production Next.js build verification'],
            ],
          },
        ],
      },
    ],
  },
  {
    id: 'environment',
    category: 'Getting Started',
    title: 'Environment & Configuration',
    description:
      'Complete reference for every environment variable in backend/.env covering trading modes, AI providers, exit protection, and persistence.',
    readTime: '4 min read',
    sections: [
      {
        id: 'env-reference',
        title: 'Environment Variables Reference',
        blocks: [
          {
            type: 'table',
            headers: ['Variable', 'Default', 'Description'],
            rows: [
              ['PAPER_MODE', 'true', 'true = simulated paper execution ($100,000); false = live exchange order routing'],
              ['TIMEFRAME', '5m', 'Initial active timeframe across chart, engine, and ML registry (1m, 5m, 15m, 1h, 4h, 1d)'],
              ['LLM_PROVIDER', 'ollama', 'Primary AI reasoning engine: ollama, gemini, deepseek, openai, or none'],
              ['OLLAMA_URL', 'http://localhost:11434', 'Local or remote Ollama server URL'],
              ['OLLAMA_MODEL', 'llama3.2', 'Preferred Ollama model (auto-resolves installed tags via /api/tags)'],
              ['GEMINI_API_KEY', '(empty)', 'Google AI Studio key; acts as automatic fallback when Ollama is offline or primary=gemini'],
              ['GEMINI_MODEL', 'gemini-3.5-flash-lite', 'Preferred Gemini model with automatic version fallback chain'],
              ['LLM_COST_MODE', 'eco', 'local_only ($0 cloud), eco (LLM on actionable setups only), or full'],
              ['LLM_DAILY_CALL_BUDGET', '0', 'Daily cloud LLM call cap (0 = unlimited; set positive integer to enforce a cap)'],
              ['LLM_DAILY_TOKEN_BUDGET', '0', 'Daily cloud token cap (0 = unlimited)'],
              ['BREAKEVEN_TRIGGER_R', '0.85', 'Unrealized R-multiple that moves SL to breakeven + round-trip fee buffer'],
              ['BREAKEVEN_FEE_BUFFER_PCT', '0.0018', 'Safety buffer above/below entry (0.18%) so breakeven exits clear fees'],
              ['TRAILING_TRIGGER_R', '1.25', 'Unrealized R-multiple that activates peak-tracking trailing stop'],
              ['TRAILING_STOP_R', '0.55', 'Trailing stop distance behind peak price (fraction of initial 1R stop)'],
              ['MIN_FLIP_CONFIDENCE', '0.62', 'Minimum confidence required for an automated opposite-side position flip'],
              ['BITGET_API_KEY / SECRET / PASSPHRASE', '(empty)', 'Optional Bitget Trade-Only API keys (not required for paper mode or live public prices)'],
              ['BITGET_DEMO', 'true', 'Routes authenticated Bitget keys to Bitget sandbox/testnet when true'],
              ['SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY', '(empty)', 'Optional Supabase PostgreSQL cloud sync (local 3NF SQLite WAL runs automatically if omitted)'],
              ['MASTER_ENCRYPTION_KEY', '(auto)', 'Fernet AES key for encrypting stored exchange credentials; auto-generated locally if blank'],
              ['SEARXNG_URL', '(empty)', 'Optional self-hosted SearXNG URL (e.g. http://localhost:8888) for open-source breaking news search'],
            ],
          },
          {
            type: 'callout',
            kind: 'warning',
            title: 'Restart Required After Editing .env',
            text: 'Because backend/server.py loads backend/.env once on startup, press Ctrl + C and re-run npm run dev whenever you edit environment variables.',
          },
        ],
      },
    ],
  },

  // ───────────────────────────────────────────────────────────────────────────
  // 2. TRADING TERMINAL & EXECUTION
  // ───────────────────────────────────────────────────────────────────────────
  {
    id: 'terminal-guide',
    category: 'Trading Terminal & Execution',
    title: 'Trading Terminal & Order Ticket',
    description:
      'Navigate the Trade workspace: live candlestick charts, symbol tabs, Market & Limit order ticket, blotter tabs, and real-time AI Signal panel.',
    readTime: '4 min read',
    sections: [
      {
        id: 'workspace-layout',
        title: 'Terminal Layout',
        blocks: [
          {
            type: 'bullets',
            items: [
              { title: 'Top Navigation Bar', text: 'Switch between Trade, Portfolio, Strategies, ML Lab, Settings, and Docs. Displays live Equity, Day P&L, Start/Pause Auto button, PAPER/LIVE mode pill, and backend connection heartbeat.' },
              { title: 'Symbol & Timeframe Strip', text: 'Click any watchlist symbol to inspect its live chart, indicators, and AI signals. Switch timeframe (1m–1d) to synchronize chart bars, cycle speed, stop floors, and ML models simultaneously.' },
              { title: 'Interactive Chart', text: 'Live candlestick chart with real-time price updates synced from Bitget public/authenticated feeds.' },
              { title: 'Order Ticket (Right Rail)', text: 'Submit manual Market or Limit orders with Auto Kelly sizing or quick allocation presets (10%, 25%, 50%), plus optional custom Stop-Loss and Take-Profit prices.' },
              { title: 'AI Signal Panel (Right Rail)', text: 'Displays latest Orchestrator decision, ML P(up), active tool calls executed (with hover latency/summaries), 2×2 specialist glance grid, and live cost-mode toggle ($0 Local / Eco / Full).' },
              { title: '4-Tab Blotter (Bottom)', text: 'Inspect live Positions (with inline SL/TP edit & Close), closed Trade History (net of fees), AI Activity (full agent deliberations & tool traces), and live News headlines.' },
            ],
          },
        ],
      },
      {
        id: 'order-types',
        title: 'Market vs. Limit Orders & Market Modes',
        blocks: [
          {
            type: 'table',
            headers: ['Feature', 'Spot Mode', 'Futures Mode'],
            rows: [
              ['Allowed Directions', 'LONG only (naked SHORT blocked)', 'LONG and SHORT'],
              ['Leverage', '1x (cash)', '1x up to Leverage Cap (default 3x, max 5x cap)'],
              ['Margin Mode', 'Cash', 'Isolated or Cross (configurable in Settings → Trading & Risk)'],
              ['Simulated Taker Fee', '10 bps (0.10%) per side', '6 bps (0.06%) per side'],
              ['Market Order Fill', 'Instant at live Ask (buy) / Bid (sell)', 'Instant at live Ask (buy) / Bid (sell)'],
              ['Limit Order Matching', 'Rests in pending queue until Ask ≤ Limit (LONG)', 'Rests until Ask ≤ Limit (LONG) or Bid ≥ Limit (SHORT)'],
            ],
          },
        ],
      },
    ],
  },
  {
    id: 'acid-execution',
    category: 'Trading Terminal & Execution',
    title: 'ACID Execution Engine',
    description:
      'How NeuroTrade enforces banking-grade Atomicity, Consistency, Isolation, and Durability across every trade, bracket modification, and limit fill.',
    readTime: '4 min read',
    sections: [
      {
        id: 'acid-guarantees',
        title: 'The Four ACID Guarantees',
        blocks: [
          {
            type: 'cards',
            columns: 2,
            items: [
              {
                badge: 'Atomicity',
                title: 'Single-Transaction Commits',
                text: 'Every OPEN, MODIFY, and CLOSE writes to order_events, trades, positions, and portfolios inside one BEGIN IMMEDIATE SQLite WAL transaction. Any failure rolls back both disk and in-memory state.',
              },
              {
                badge: 'Consistency',
                title: 'Pre-Trade Invariant Checks',
                text: 'Validates available margin, deducts realistic bid/ask slippage + exchange taker fees, rejects inverted SL/TP brackets, and enforces Spot long-only and drawdown halt guards.',
              },
              {
                badge: 'Isolation',
                title: 'Serialized Execution Lock',
                text: 'An asyncio.Lock (_tx_lock) serializes manual UI clicks, automated agent cycles, limit-order fills, and 4-second exit checks so two paths can never double-close or race on the same position.',
              },
              {
                badge: 'Durability',
                title: 'WAL + Idempotent Order IDs',
                text: 'SQLite runs with journal_mode=WAL and synchronous=FULL, mirrored to Supabase. Every request carries a unique clientOrderId enforced by a UNIQUE index so accidental double-clicks replay safely with zero duplicate fills.',
              },
            ],
          },
        ],
      },
      {
        id: 'order-lifecycle',
        title: 'Same-ID Trade Lifecycle & Audit Ledger',
        blocks: [
          {
            type: 'paragraph',
            text: 'Unlike naive bots that insert disconnected buy and sell rows, NeuroTrade maintains a single canonical trade_id that transitions cleanly from OPEN to CLOSED, backed by an immutable append-only order_events audit ledger.',
          },
          {
            type: 'flow',
            steps: [
              { step: '1', title: 'OPEN (or PENDING Limit)', detail: 'Entry fee deducted from cash, margin reserved, position created, and OPEN event appended to order_events.' },
              { step: '2', title: 'MODIFY / TRAIL', detail: 'Manual SL/TP edits or automatic Breakeven/Trailing Stop ratchets update the open position and sync to DB.' },
              { step: '3', title: 'CLOSE', detail: 'Exit executes at live Bid/Ask, net PnL = grossPnL − entryFee − exitFee, trade transitions to CLOSED, and CLOSE event is logged.' },
            ],
          },
        ],
      },
    ],
  },
  {
    id: 'exit-protection',
    category: 'Trading Terminal & Execution',
    title: 'Breakeven, Trailing Stops & Risk Engine',
    description:
      'How open positions are protected automatically so profitable moves near Take Profit lock in gains instead of reversing into losses.',
    badge: 'Updated',
    readTime: '4 min read',
    sections: [
      {
        id: 'profit-protection-lifecycle',
        title: 'Automatic Profit Protection Lifecycle',
        blocks: [
          {
            type: 'paragraph',
            text: 'Every 4 seconds, check_exits() inspects the live ticker mark price for each open position, updates its highest/lowest favorable peak price since entry, and ratchets the Stop-Loss monotonically in the profitable direction.',
          },
          {
            type: 'flow',
            steps: [
              {
                step: 'Entry',
                title: 'Initial Volatility Bracket (1.0R / 2.2R)',
                detail: 'Stop distance = max(1.5 × ATR, timeframe stop floor). Take Profit defaults to 2.2 × stop distance.',
              },
              {
                step: '+0.85R',
                title: 'Automatic Breakeven Lock',
                detail: 'Once unrealized move reaches +0.85R, SL automatically jumps to Entry ± 0.18% (covering round-trip fees + spread) so the trade can no longer turn into a net loss.',
              },
              {
                step: '+1.25R',
                title: 'Dynamic Trailing Stop',
                detail: 'Above +1.25R, SL trails behind the live peak price by 0.55 × initial 1R distance. If price gets 90% to TP and reverses, it closes in net profit as trailing-stop.',
              },
              {
                step: '+2.20R',
                title: 'Full Take-Profit Exit',
                detail: 'If momentum continues all the way through target, the position closes cleanly at take-profit.',
              },
            ],
          },
          {
            type: 'callout',
            kind: 'info',
            title: 'Why Automated FLAT Does Not Close Open Positions',
            text: 'A neutral FLAT signal from the Orchestrator means "no strong fresh entry right now." Automated FLAT holds your open position so the SL / Breakeven / Trailing Stop / TP bracket manages the exit instead of churning fees on consolidation candles. Automated opposite-side flips require both min_hold_seconds and high reversal confidence (≥ 0.62).',
          },
        ],
      },
      {
        id: 'risk-gates',
        title: 'Portfolio Risk Gates & Kelly Position Sizing',
        blocks: [
          {
            type: 'table',
            headers: ['Control', 'Default', 'Behavior'],
            rows: [
              ['Max Risk Per Trade', '2% of equity', 'Scales position size dynamically by equity × max_risk × confidence / stop_distance'],
              ['Max Total Exposure', '60% of equity', 'Blocks new automated opens when total margin utilization reaches the cap'],
              ['Max Drawdown Halt', '15% from peak', 'Automatically halts new automated entries until drawdown recovers or account is reset'],
              ['Leverage Cap', '5.0x', 'Hard upper bound on futures leverage and liquidation-safe stop clamping (stop ≤ 0.5 / leverage)'],
              ['Fee-Adjusted Edge Tool', '≥ 2.0x TP/Cost', 'Vetoes automated entries where expected Take-Profit is less than 2× round-trip fees + live spread'],
            ],
          },
        ],
      },
    ],
  },
  {
    id: 'timeframes',
    category: 'Trading Terminal & Execution',
    title: 'Multi-Timeframe Synchronization',
    description:
      'Switching timeframes synchronizes charts, agent cadence, minimum stop floors, higher-timeframe checks, and the active ML model.',
    readTime: '3 min read',
    sections: [
      {
        id: 'timeframe-profiles',
        title: 'Timeframe Profiles (1m to 1d)',
        blocks: [
          {
            type: 'table',
            headers: ['Timeframe', 'Style', 'Cycle Speed', 'Min Hold', 'Min Stop Floor', 'Higher-TF Check'],
            rows: [
              ['1m', 'Scalping', '25s', '90s', '0.20%', '5m'],
              ['5m', 'Intraday (Default)', '45s', '300s (5m)', '0.40%', '15m'],
              ['15m', 'Intraday Swing', '60s', '900s (15m)', '0.60%', '1h'],
              ['1h', 'Swing', '120s', '3600s (1h)', '0.80%', '4h'],
              ['4h', 'Positional', '180s', '14400s (4h)', '1.00%', '1d'],
              ['1d', 'Daily Portfolio', '300s', '86400s (1d)', '1.50%', '1d'],
            ],
          },
          {
            type: 'callout',
            kind: 'tip',
            title: 'Recommended Timeframes for Cleaner Profit Factor',
            text: '1m candles carry heavy microstructure noise relative to exchange taker fees. Prefer 5m, 15m, or 1h when optimizing win rate and reward-to-fee ratio.',
          },
        ],
      },
    ],
  },

  // ───────────────────────────────────────────────────────────────────────────
  // 3. AI & MACHINE LEARNING
  // ───────────────────────────────────────────────────────────────────────────
  {
    id: 'ai-agents',
    category: 'AI & Machine Learning',
    title: '5-Agent Committee & ReAct Tool Calling',
    description:
      'How Sentiment, Technical, ML, Risk, and the Tool-Calling Orchestrator deliberate every cycle and verify setups with real market tools.',
    readTime: '5 min read',
    sections: [
      {
        id: 'agent-roster',
        title: 'The Five Specialized Agents',
        blocks: [
          {
            type: 'cards',
            columns: 2,
            items: [
              {
                badge: 'Agent 1',
                title: 'Sentiment Agent',
                text: 'Aggregates live headlines from 8 open-source RSS/JSON feeds (CoinDesk, CoinTelegraph, Decrypt, CryptoNews, Bitcoin Magazine, CryptoCompare, Reddit, Google News + optional SearXNG) with headline-hash caching.',
              },
              {
                badge: 'Agent 2',
                title: 'Technical Agent',
                text: 'Computes RSI(14), MACD histogram, EMA(12/26) spread, Bollinger %B, ATR(14), and OBV slope — volatility-normalized so signals scale uniformly across 1m through 1d.',
              },
              {
                badge: 'Agent 3',
                title: 'ML Ensemble Agent',
                text: 'Runs timeframe-matched XGBoost + 2-layer PyTorch LSTM (32-bar window) to forecast P(up) and expected return, attaching exact TreeSHAP and LSTM layer attributions.',
              },
              {
                badge: 'Agent 4',
                title: 'Risk Gate',
                text: 'Pure capital-protection officer. Checks exposure, drawdown, and Kelly sizing — never dilutes directional signal conviction.',
              },
            ],
          },
          {
            type: 'paragraph',
            text: 'Agent 5 — the Tool-Using Orchestrator — first builds a calibrated Quant Proposal from Technical, ML, and Sentiment. On quiet FLAT candles with no open position, the Eco Flat-Bar Gate exits in < 1 ms at zero LLM cost. On actionable setups, the Orchestrator enters a bounded ReAct Tool-Calling loop (max 3 steps).',
          },
        ],
      },
      {
        id: 'callable-tools',
        title: 'The 5 Live Agent Tools',
        blocks: [
          {
            type: 'table',
            headers: ['Tool Name', 'What It Inspects Live', 'Protection Provided'],
            rows: [
              ['check_higher_timeframe', 'Higher-TF candle trend, RSI, EMA spread & ADX(14) regime (TRENDING vs CHOPPY)', 'Avoids fading strong higher-timeframe trends or chopping in low-ADX ranges'],
              ['get_orderbook_liquidity', 'Live Bitget bid/ask spread (bps), top-5 USD depth & orderbook imbalance', 'Vetoes illiquid entries when spread > 25 bps'],
              ['check_fee_adjusted_edge', 'Compares expected TP target vs round-trip taker fees + live bid/ask spread', 'Vetoes setups with reward-to-cost ratio < 2.0x'],
              ['inspect_recent_trade_memory', 'Queries recent closed trades on the symbol for win rate & consecutive losses', 'Activates anti-tilt penalty on 3+ consecutive losses'],
              ['search_breaking_news', 'Runs on-demand live news + SearXNG search for sudden volatility catalysts', 'Detects hacks, ETF approvals, macro shocks, or liquidation cascades'],
            ],
          },
          {
            type: 'paragraph',
            text: 'Every tool invocation, argument payload, millisecond latency, caller (ollama:llama3.2:latest, gemini, or local-agent), and observation summary is logged in toolTrace and rendered in the AI Signal panel and AI Activity blotter.',
          },
        ],
      },
    ],
  },
  {
    id: 'llm-providers',
    category: 'AI & Machine Learning',
    title: 'Ollama Local AI & Cloud LLM Routing',
    description:
      'Run native function-calling tool selection locally with Ollama (llama3.2) at $0 cost, with automatic unlimited Gemini failover.',
    badge: 'Updated',
    readTime: '4 min read',
    sections: [
      {
        id: 'ollama-tool-calling',
        title: 'Native Local Tool Selection with Ollama',
        blocks: [
          {
            type: 'paragraph',
            text: 'When LLM_PROVIDER=ollama (the default), NeuroTrade routes both structured JSON reasoning and multi-step ReAct agent tool selection directly to your local Ollama server (/api/chat with OpenAI-compatible function schemas).',
          },
          {
            type: 'bullets',
            items: [
              { title: 'Automatic Model Tag Resolution', text: 'Queries GET /api/tags and matches your configured OLLAMA_MODEL automatically (e.g., llama3.2 → llama3.2:latest), eliminating 404 mismatches.' },
              { title: 'Native Tools + JSON Fallback', text: 'Uses Ollama native tool_calls on tool-capable models (llama3.2, llama3.1, qwen2.5, mistral) and automatically switches to a structured JSON tool-selection loop if an older model does not support native tools.' },
              { title: 'Zero Cloud Cost in $0 Local Mode', text: 'Switching to $0 Local in the AI Signal panel blocks all cloud API calls while still letting local Ollama select tools (degrading cleanly to the deterministic local tool chain if Ollama is stopped).' },
            ],
          },
        ],
      },
      {
        id: 'failover-and-modes',
        title: 'Failover Chain & Cost Modes',
        blocks: [
          {
            type: 'table',
            headers: ['Mode', 'Sentiment Scoring', 'Orchestrator Tool Selection', 'Cloud Budget Cap'],
            rows: [
              ['$0 Local (local_only)', 'Local lexicon ($0)', 'Local Ollama → Deterministic Local Tool Chain ($0)', 'Cloud completely disabled'],
              ['Eco (Default)', 'Local lexicon ($0)', 'Primary (Ollama) → Automatic Gemini fallback on actionable setups only', 'Unlimited by default (LLM_DAILY_CALL_BUDGET=0)'],
              ['Full', 'LLM on changed headlines (hash-cached)', 'Primary (Ollama) → Automatic Gemini fallback every cycle', 'Unlimited by default (optional cap via env/API)'],
            ],
          },
          {
            type: 'code',
            language: 'bash',
            filename: 'Verify Ollama status & installed models',
            code: 'ollama list\ncurl http://localhost:8000/api/ollama/status',
          },
        ],
      },
    ],
  },
  {
    id: 'ml-lab',
    category: 'AI & Machine Learning',
    title: 'ML Lab: XGBoost & PyTorch LSTM',
    description:
      'Transparent multi-timeframe machine learning: leak-free chronological splits, TreeSHAP feature attribution, LSTM temporal saliency, and OHLCV data health.',
    readTime: '4 min read',
    sections: [
      {
        id: 'features-and-models',
        title: 'Model Architecture & 9-Feature Contract',
        blocks: [
          {
            type: 'paragraph',
            text: 'Each timeframe saves an independent model bundle in backend/models/saved/{timeframe}/ containing xgb.json, lstm.pt (with feature scalers), and metadata.json. Switching timeframes automatically loads the matching bundle.',
          },
          {
            type: 'table',
            headers: ['Feature', 'Computation', 'Purpose'],
            rows: [
              ['return_1 / return_3 / return_6', '1-, 3-, and 6-bar percentage returns', 'Short-term momentum and mean-reversion velocity'],
              ['rsi', 'RSI(14)', 'Overbought / oversold regime detection'],
              ['macd_hist', 'MACD histogram / close', 'Scale-invariant trend acceleration'],
              ['ema_cross', '(EMA12 − EMA26) / EMA26', 'Trend direction and separation strength'],
              ['boll_pct_b', '(close − BB_low) / (BB_high − BB_low)', 'Normalized Bollinger Band stretch'],
              ['atr_pct', 'ATR(14) / close', 'Relative per-bar volatility regime'],
              ['vol_norm', '50-bar rolling volume z-score (clipped ±5)', 'Breakout confirmation & volume spikes'],
            ],
          },
          {
            type: 'callout',
            kind: 'info',
            title: 'Leak-Free Chronological Validation',
            text: 'Training drops the first 50 warmup bars and inserts a strict 32-bar purge gap (SEQ_LEN) between train and validation windows so zero LSTM sequences leak future information into validation metrics.',
          },
        ],
      },
      {
        id: 'explainability',
        title: 'Reading Explainability Panels',
        blocks: [
          {
            type: 'bullets',
            items: [
              { title: 'XGBoost Per-Bar TreeSHAP', text: 'Uses exact pred_contribs=True log-odds attributions. Positive (green) bars show features pushing P(up) higher right now; negative (red) bars show bearish drivers.' },
              { title: 'PyTorch LSTM 32-Bar Attribution', text: 'Computes exact input × gradient saliency grouped across Recent 4 bars, Mid 12 bars, and Early 16 bars, plus hidden norm ||h|| and return z-score.' },
              { title: 'Time-Series Health Monitor', text: 'Tracks strict UTC candles persisted in backend/data/ohlcv_store.db with automatic deduplication and gap counting per symbol/timeframe.' },
            ],
          },
        ],
      },
    ],
  },

  // ───────────────────────────────────────────────────────────────────────────
  // 4. PORTFOLIO & STRATEGY TOOLS
  // ───────────────────────────────────────────────────────────────────────────
  {
    id: 'portfolio-optimizer',
    category: 'Portfolio & Strategy Tools',
    title: 'Dynamic Multi-Asset Portfolio Optimizer',
    description:
      '100% live symbol discovery, multi-source historical alignment across global markets and connected exchanges, and 4 quantitative allocation models.',
    badge: 'Updated',
    readTime: '5 min read',
    sections: [
      {
        id: 'live-sources',
        title: 'Zero Hardcoded Data — Live Discovery & Search',
        blocks: [
          {
            type: 'paragraph',
            text: 'Every basket, ticker suggestion, search result, historical price series, market benchmark, and Treasury risk-free yield is resolved dynamically at runtime — zero symbols or presets are hardcoded.',
          },
          {
            type: 'bullets',
            items: [
              { title: 'All Markets (Auto)', text: 'Routes exchange pairs (e.g., BTC/USDT, ETH/USDT) directly to your active connected exchange (Bitget, Binance, Bybit) and routes global equities, NSE/BSE India stocks, ETFs, and indices to the global market feed, aligning mixed portfolios by UTC calendar date.' },
              { title: 'Connected Exchanges', text: 'Automatically surfaces every exchange you add in Settings → Exchange, discovering top liquid spot markets sorted by live 24h quote volume (dynamically excluding dollar-pegged stablecoins from presets) and fetching paginated daily OHLCV history.' },
              { title: 'Live Screener Baskets', text: 'Dynamically discovers live NSE India Leaders (by market cap), US Most Active, US Tech Growth, Top US ETFs, Top Cryptocurrencies, and your active Watchlist.' },
              { title: 'Live Risk-Free Rate & Benchmark', text: 'Fetches live Treasury yields for Sharpe calculations and resolves the matching regional/asset-class index dynamically (or accepts any custom benchmark/rate override).' },
            ],
          },
        ],
      },
      {
        id: 'allocation-models',
        title: 'The 4 Quantitative Allocation Models',
        blocks: [
          {
            type: 'table',
            headers: ['Model', 'Method ID', 'How It Computes Weights', 'Best Used For'],
            rows: [
              ['Max Sharpe (Ledoit-Wolf)', 'markowitz_shrunk', 'Maximizes (wᵀμ − r_f) / √(wᵀΣ_LW w) using Ledoit-Wolf shrinkage covariance + SLSQP box constraints', 'Return-seeking portfolios with stabilized covariance'],
              ['Hierarchical Risk Parity (HRP)', 'hrp', 'Ward linkage clustering on correlation distance + quasi-diagonalization + recursive bisection (never inverts Σ)', 'Correlated multi-asset baskets; robust out-of-sample'],
              ['Minimum Variance', 'min_var', 'Minimizes wᵀΣ_LW w subject to simplex & max-weight cap', 'Capital preservation / lowest drawdown'],
              ['Inverse Volatility', 'inv_vol', 'Allocates w_i ∝ 1 / σ_i projected onto box constraints', 'Simple, transparent volatility parity'],
            ],
          },
          {
            type: 'paragraph',
            text: 'Every run persists weights and metrics to portfolio_optimizations and optimization_weights in the 3NF database, and outputs per-asset Marginal Risk Contribution (MRC %), correlation heatmaps, plain-English weight explanations, and a backtest equity curve comparing Optimized vs. Equal-Weight vs. Live Benchmark.',
          },
        ],
      },
    ],
  },
  {
    id: 'strategy-studio',
    category: 'Portfolio & Strategy Tools',
    title: 'Python Strategy Studio & Backtester',
    description:
      'Author custom quantitative trading rules in Python, validated by an AST security sandbox and tested with realistic fee-adjusted execution.',
    readTime: '4 min read',
    sections: [
      {
        id: 'strategy-contract',
        title: 'Strategy Contract (`generate_signals`)',
        blocks: [
          {
            type: 'paragraph',
            text: 'Every strategy defines a single function generate_signals(df) receiving an OHLCV DataFrame (columns: open, high, low, close, volume) and returning a DataFrame indexed identically with signal (-1.0 to +1.0), confidence (0.0 to 1.0), and reason.',
          },
          {
            type: 'code',
            language: 'python',
            filename: 'example_strategy.py',
            code: `def generate_signals(df):
    """EMA(12/26) momentum crossover filtered by RSI(14)."""
    close = df["close"].astype(float)
    ema_fast = ta.trend.EMAIndicator(close, window=12).ema_indicator()
    ema_slow = ta.trend.EMAIndicator(close, window=26).ema_indicator()
    rsi = ta.momentum.RSIIndicator(close, window=14).rsi()

    spread = ((ema_fast - ema_slow) / ema_slow).fillna(0.0)
    signal = pd.Series(0.0, index=df.index)
    signal[(spread > 0.002) & (rsi > 45) & (rsi < 72)] = 0.8
    signal[(spread < -0.002) & (rsi < 55) & (rsi > 28)] = -0.8

    conf = (spread.abs() * 25.0).clip(0.2, 0.95)
    return pd.DataFrame(
        {"signal": signal, "confidence": conf, "reason": "EMA(12/26) + RSI filter"},
        index=df.index,
    )`,
          },
        ],
      },
      {
        id: 'ast-sandbox',
        title: 'AST Security Sandbox Rules',
        blocks: [
          {
            type: 'bullets',
            items: [
              { title: 'Allowed Libraries (Pre-Injected)', text: 'numpy (np), pandas (pd), ta (technical analysis library), and math.' },
              { title: 'Blocked Operations', text: 'All OS, filesystem, subprocess, network, socket, reflection, dunder attribute access (__class__, __builtins__), eval/exec, and file open() calls are statically rejected by Python AST inspection before execution.' },
              { title: 'Code Size Limit', text: 'Up to 25 KB per strategy. Backtests apply configurable fee_bps (default 6 bps per side) and support long-only or long/short toggling.' },
            ],
          },
        ],
      },
    ],
  },

  // ───────────────────────────────────────────────────────────────────────────
  // 5. OPERATIONS & API
  // ───────────────────────────────────────────────────────────────────────────
  {
    id: 'exchanges-security',
    category: 'Operations & API',
    title: 'Exchange Connections, Encryption & 3NF Database',
    description:
      'How exchange API credentials are encrypted at rest with Fernet AES, and how local SQLite WAL syncs automatically to Supabase PostgreSQL.',
    readTime: '4 min read',
    sections: [
      {
        id: 'exchange-connections',
        title: 'Connecting Exchanges Safely',
        blocks: [
          {
            type: 'paragraph',
            text: 'Navigate to Settings → Exchange to register credentials for Bitget, Binance, Bybit, or Zerodha Kite. Connected exchanges also appear automatically inside the Portfolio Optimizer as live market data sources.',
          },
          {
            type: 'callout',
            kind: 'danger',
            title: 'Golden Security Rules',
            text: 'Always create Trade-Only API keys with Withdrawals DISABLED and IP restrictions enabled. Never paste a wallet seed phrase or private key into any trading platform.',
          },
          {
            type: 'bullets',
            items: [
              { title: 'Fernet AES-128-CBC + HMAC-SHA256', text: 'API keys, secrets, and passphrases are encrypted before touching SQLite or Supabase. The UI only ever receives masked previews (e.g., bg_4••••9f2a).' },
              { title: 'Master Key Management', text: 'Provide MASTER_ENCRYPTION_KEY in backend/.env for deterministic deployments, or let NeuroTrade auto-generate a gitignored key at backend/data/.master.key.' },
            ],
          },
        ],
      },
      {
        id: 'database-schema',
        title: '3NF Persistence Layer (SQLite WAL + Supabase)',
        blocks: [
          {
            type: 'paragraph',
            text: 'NeuroTrade maintains an identical 11-table Third Normal Form (3NF) schema across local SQLite (backend/data/neurotrade.db) and optional Supabase PostgreSQL (backend/supabase_schema.sql).',
          },
          {
            type: 'table',
            headers: ['Table', 'Purpose'],
            rows: [
              ['exchanges & exchange_credentials', 'Supported exchanges, fee tiers, and Fernet-encrypted API key profiles'],
              ['assets & portfolios', 'Canonical asset registry and portfolio capital, mode, leverage, and risk limits'],
              ['positions & trades', 'Live open positions and same-ID trade lifecycle history (OPEN → CLOSED)'],
              ['order_events', 'Immutable ACID audit ledger with UNIQUE(client_order_id) idempotency'],
              ['decision_cycles & agent_signals', 'Per-cycle Orchestrator decisions normalized with per-agent specialist outputs'],
              ['portfolio_optimizations & optimization_weights', 'Saved quantitative portfolio runs and per-asset target allocations'],
              ['strategies', 'Custom Python strategies and latest backtest metrics'],
            ],
          },
        ],
      },
    ],
  },
  {
    id: 'api-reference',
    category: 'Operations & API',
    title: 'REST API Reference',
    description:
      'Complete endpoint directory exposed by the FastAPI Gateway (http://localhost:8000) and proxied through Next.js (/api/*).',
    badge: 'REST',
    readTime: '6 min read',
    sections: [
      {
        id: 'api-trade',
        title: 'Trade Execution & Market Data',
        blocks: [
          {
            type: 'endpoints',
            items: [
              { method: 'GET', path: '/health', summary: 'Gateway health check and mounted microservice list' },
              { method: 'GET', path: '/api/status', summary: 'Engine run state, cycle counter, mode, LLM stats, timeframe, and loaded ML models' },
              { method: 'GET', path: '/api/portfolio', summary: 'Live equity, cash, used/available margin, open PnL, positions, and pending limit orders' },
              { method: 'POST', path: '/api/trade', summary: 'ACID order router: open (market/limit), close, closeAll, modify (SL/TP), cancelOrder', params: 'action, symbol, side, orderType, notionalUsd, limitPrice, stopLoss, takeProfit, clientOrderId' },
              { method: 'GET', path: '/api/orders', summary: 'Immutable ACID order_events audit ledger and resting pending limit orders', params: 'limit=50' },
              { method: 'GET', path: '/api/trades', summary: 'Recent open and closed trade lifecycle records', params: 'limit=50' },
              { method: 'GET', path: '/api/decisions', summary: 'Recent Orchestrator decisions with agent votes and ReAct toolTrace', params: 'limit=30' },
              { method: 'GET', path: '/api/candles', summary: 'Live OHLCV candlestick series for charting', params: 'symbol, limit=200' },
              { method: 'GET', path: '/api/ticks', summary: 'Live ticker prices, bid/ask, 24h change, and volume across watchlist' },
              { method: 'GET', path: '/api/symbols', summary: 'Active trading watchlist symbols with live prices' },
              { method: 'POST', path: '/api/symbols', summary: 'Add or remove a symbol from the active agent loop', params: 'action (add|remove), symbol' },
              { method: 'POST', path: '/api/engine/start', summary: 'Start the autonomous multi-agent trading loop' },
              { method: 'POST', path: '/api/engine/stop', summary: 'Pause the autonomous trading loop' },
              { method: 'POST', path: '/api/mode', summary: 'Switch between paper and live trading modes', params: 'mode (paper|live)' },
              { method: 'POST', path: '/api/timeframe', summary: 'Synchronize active timeframe across engine, chart, and ML registry', params: 'timeframe (1m|5m|15m|1h|4h|1d)' },
              { method: 'GET', path: '/api/risk', summary: 'Current risk limits, market product (spot/futures), margin mode, and leverage' },
              { method: 'POST', path: '/api/risk', summary: 'Update risk limits, product, marginMode, or leverage live' },
              { method: 'POST', path: '/api/reset', summary: 'Reset paper account balance to $100,000 and clear simulated history' },
              { method: 'GET', path: '/api/news', summary: 'Live multi-source crypto headlines with sentiment classification', params: 'symbol, refresh, q' },
              { method: 'GET', path: '/api/llm/config', summary: 'Live LLM call counters, token usage, active Ollama/Gemini models, and cost mode' },
              { method: 'POST', path: '/api/llm/config', summary: 'Update costMode (local_only|eco|full), daily budgets, searxngUrl, or reset counters' },
            ],
          },
        ],
      },
      {
        id: 'api-portfolio',
        title: 'Dynamic Portfolio Optimizer',
        blocks: [
          {
            type: 'endpoints',
            items: [
              { method: 'GET', path: '/api/portfolio/presets', summary: 'Live discovered baskets, tickers, data sources, live Treasury risk-free rate, and saved history', params: 'source=auto, refresh=false' },
              { method: 'GET', path: '/api/portfolio/sources', summary: 'List all available data sources (Auto, Global Markets, connected exchanges, watchlist)' },
              { method: 'GET', path: '/api/portfolio/search', summary: 'Real-time symbol search across global markets and connected CCXT exchanges', params: 'q, source=auto, limit=20' },
              { method: 'POST', path: '/api/portfolio/optimize', summary: 'Run Ledoit-Wolf Markowitz, HRP, Min Variance, or Inverse Volatility optimization & persist to DB', params: 'symbols[], method, period, capital, max_weight, source, benchmark?, risk_free_rate?' },
            ],
          },
        ],
      },
      {
        id: 'api-ml-strategies-settings',
        title: 'ML Lab, Strategy Studio & Settings',
        blocks: [
          {
            type: 'endpoints',
            items: [
              { method: 'GET', path: '/api/ml', summary: 'Live XGBoost + LSTM prediction with TreeSHAP and 32-bar layer attributions', params: 'symbol' },
              { method: 'GET', path: '/api/ml/meta', summary: 'Multi-timeframe model registry matrix, OHLCV store stats, and training job status' },
              { method: 'POST', path: '/api/ml/train', summary: 'Trigger background training for one timeframe or all timeframes', params: 'timeframe (5m|all|...), bars, epochs' },
              { method: 'POST', path: '/api/ml/reload', summary: 'Hot-reload saved model artifacts from disk without restarting the server' },
              { method: 'GET', path: '/api/strategies', summary: 'List saved Python strategies and latest backtest metrics' },
              { method: 'POST', path: '/api/strategies', summary: 'AST-validate and save a custom Python strategy' },
              { method: 'POST', path: '/api/strategies/backtest', summary: 'Execute an AST-sandboxed fee-adjusted historical backtest', params: 'code_python, symbol, timeframe, period, capital, fee_bps, allow_short' },
              { method: 'POST', path: '/api/strategies/{id}/toggle', summary: 'Activate or deactivate a saved strategy' },
              { method: 'DELETE', path: '/api/strategies/{id}', summary: 'Delete a saved strategy' },
              { method: 'GET', path: '/api/connections', summary: 'List registered exchanges, masked credentials, and DB status' },
              { method: 'POST', path: '/api/connections', summary: 'Encrypt with Fernet AES and save a new exchange credential profile' },
              { method: 'POST', path: '/api/connections/{id}/activate', summary: 'Switch the active exchange credential profile' },
              { method: 'DELETE', path: '/api/connections/{id}', summary: 'Remove a saved exchange credential profile' },
              { method: 'GET', path: '/api/ollama/status', summary: 'Check live Ollama connectivity, installed models, and tool-calling readiness' },
              { method: 'GET', path: '/api/debug', summary: 'Rolling 100-entry exchange API call telemetry log' },
              { method: 'GET', path: '/api/docs', summary: 'Read editable user playbook (docs/NEUROTRADE_GUIDE.md)' },
              { method: 'POST', path: '/api/docs', summary: 'Persist user playbook edits to disk' },
            ],
          },
          {
            type: 'callout',
            kind: 'tip',
            title: 'Interactive OpenAPI / Swagger UI',
            text: 'When the backend is running, you can also test every endpoint interactively with live schemas at http://localhost:8000/docs.',
          },
        ],
      },
    ],
  },
  {
    id: 'version-control-releases',
    category: 'Operations & API',
    title: 'Version Control & Release Engineering',
    description:
      'Production branching model, Conventional Commits, Git safety hooks, automated SemVer releases, GitHub Actions CI/CD, and zero-downtime rollback runbooks.',
    badge: 'CI/CD',
    readTime: '5 min read',
    sections: [
      {
        id: 'branching-model',
        title: 'Branching & Protection Strategy',
        blocks: [
          {
            type: 'paragraph',
            text: 'NeuroTrade follows a strict trunk-based GitHub Flow paired with immutable SemVer release tags so main is always deployable and every production release maps 1-to-1 to a verified Docker image.',
          },
          {
            type: 'table',
            headers: ['Branch / Tag Pattern', 'Purpose', 'Merge / Protection Rule'],
            rows: [
              ['main', 'Production-ready trunk (always green)', 'Protected: require PR + passing CI (hygiene, backend tests, frontend build, Docker smoke) + no force-push'],
              ['feat/<scope>-<topic>', 'New features (e.g. feat/ml-triple-barrier)', 'Squash-merge into main via PR with Conventional Commit title'],
              ['fix/<scope>-<topic>', 'Bug fixes (e.g. fix/trade-trailing-stop)', 'Squash-merge into main via PR after regression test'],
              ['hotfix/vX.Y.Z', 'Urgent live trading incident patch', 'Branch from affected release tag, verify ACID tests, merge to main + tag patch vX.Y.(Z+1)'],
              ['vX.Y.Z (annotated tag)', 'Immutable production release (triggers release.yml)', 'Created via npm run release; publishes GHCR images + GitHub Release'],
              ['vX.Y.Z-rc.N', 'Release candidate for staging / paper soak', 'Automatically flagged as GitHub Pre-release (never overwrites :latest Docker tag)'],
            ],
          },
        ],
      },
      {
        id: 'conventional-commits-hooks',
        title: 'Conventional Commits & Local Git Hooks',
        blocks: [
          {
            type: 'paragraph',
            text: 'Install the repository Git hooks once per machine so commit format, secret protection, and version synchronization are enforced automatically before code ever leaves your laptop.',
          },
          {
            type: 'code',
            language: 'bash',
            filename: 'Enable repository Git hooks',
            code: 'npm run hooks:install\nnpm run release:check',
          },
          {
            type: 'bullets',
            items: [
              { title: '.githooks/commit-msg', text: 'Enforces Conventional Commits (<type>(<scope>): <description>) — feat, fix, perf, refactor, docs, test, ci, build, chore, revert — powering automated CHANGELOG generation.' },
              { title: '.githooks/pre-push', text: 'Blocks pushing tracked .env, .master.key, or SQLite .db files and runs node scripts/release.mjs --check to ensure VERSION, package.json, frontend/package.json, and backend/server.py match.' },
            ],
          },
        ],
      },
      {
        id: 'release-workflow',
        title: 'Cutting a Production Release (SemVer)',
        blocks: [
          {
            type: 'steps',
            items: [
              {
                title: 'Preview the release & auto-generated changelog (Dry Run)',
                text: 'Inspect the exact SemVer bump and Conventional Commit release notes without modifying any files.',
                code: 'npm run release -- minor --dry-run',
              },
              {
                title: 'Bump all version manifests, update CHANGELOG.md & tag',
                text: 'Synchronizes VERSION, package.json, frontend/package.json, backend/server.py, prepends CHANGELOG.md, and creates commit chore(release): vX.Y.Z + annotated tag vX.Y.Z.',
                code: 'npm run release -- minor --tag\n# Or for a release candidate:\nnpm run release -- prerelease --preid=rc --tag',
              },
              {
                title: 'Push commit & tag to trigger automated CI/CD release',
                text: 'GitHub Actions (.github/workflows/release.yml) verifies tag parity, runs the full ACID/ML/Portfolio/Next.js test suite, pushes ghcr.io images tagged :vX.Y.Z, and publishes the GitHub Release.',
                code: 'git push origin main --follow-tags',
              },
            ],
          },
        ],
      },
      {
        id: 'github-workflows-rollback',
        title: 'GitHub Actions Pipelines & Emergency Rollback',
        blocks: [
          {
            type: 'table',
            headers: ['Workflow File', 'Trigger', 'What It Executes'],
            rows: [
              ['.github/workflows/ci.yml', 'Every PR & push to main/develop', 'Secret/version hygiene, ACID & exit-protection tests, dynamic portfolio tests, ML tests, tsc + next build, Docker smoke build'],
              ['.github/workflows/release.yml', 'Push SemVer tag v*.*.*', 'Tag-vs-VERSION verification, full test gate, GHCR versioned backend/frontend images, automated GitHub Release'],
              ['.github/workflows/continuous-training.yml', 'Weekly Sunday 02:00 UTC or manual dispatch', 'Isolated ML challenger training, validation check, metrics summary & 30-day versioned model artifact upload'],
            ],
          },
          {
            type: 'callout',
            kind: 'warning',
            title: 'Instant Production Rollback Runbook',
            text: 'Because every release tag publishes an immutable container image (ghcr.io/<owner>/neurotrade-backend:vX.Y.Z), rolling back takes seconds: pin docker-compose to the previous :vX.Y.Z tag and restart, then open a git revert PR on main so Git history stays linear and auditable.',
          },
        ],
      },
    ],
  },
  {
    id: 'troubleshooting',
    category: 'Operations & API',
    title: 'Troubleshooting & Glossary',
    description:
      'Quick fixes for common runtime issues plus plain-English definitions of quantitative and trading terms used across NeuroTrade.',
    readTime: '4 min read',
    sections: [
      {
        id: 'common-issues',
        title: 'Common Issues & Quick Fixes',
        blocks: [
          {
            type: 'table',
            headers: ['Symptom', 'Cause', 'Fix'],
            rows: [
              ['Portfolio search returns empty or 404', 'Old backend process is still running without reload', 'Press Ctrl + C in your terminal and run npm run dev again'],
              ['Ollama falls back to Gemini', 'Ollama is stopped or configured model is not pulled', 'Run ollama list, pull llama3.2 (ollama pull llama3.2), and check GET /api/ollama/status'],
              ['EADDRINUSE: port 3000 or 8000', 'A previous terminal still holds the port', 'Close the earlier terminal or terminate the old node/python process'],
              ['Supabase fallback notice on boot', 'SUPABASE_URL/KEY absent or tables not created yet', 'Local 3NF SQLite WAL runs seamlessly; run backend/supabase_schema.sql in Supabase SQL Editor to enable cloud sync'],
              ['ML confidence shows ~0% on 1m bars', '1m single-bar returns are noisy or timeframe model untrained', 'Switch to 5m / 15m / 1h and train fresh models via ML Lab or npm run train'],
            ],
          },
        ],
      },
      {
        id: 'glossary',
        title: 'Platform Glossary',
        blocks: [
          {
            type: 'table',
            headers: ['Term', 'Meaning'],
            rows: [
              ['LONG / SHORT / FLAT', 'LONG profits when price rises; SHORT profits when price falls (Futures); FLAT holds cash or keeps an existing bracket untouched'],
              ['R-Multiple (1R)', 'Initial Stop-Loss distance from entry. +1R means unrealized profit equals your initial risk; +2R means double your initial risk'],
              ['Breakeven Stop', 'Automatic SL move to entry + round-trip fees (+0.18%) once a trade hits +0.85R so a winner cannot become a loss'],
              ['Trailing Stop', 'Dynamic SL that follows peak favorable price upward (LONG) or downward (SHORT) once profit reaches +1.25R'],
              ['Basis Point (bps)', '1 bp = 0.01%, 10 bps = 0.10%, 100 bps = 1.00%'],
              ['ATR', 'Average True Range — 14-bar volatility measure used to scale stops, targets, and technical indicators'],
              ['Ledoit-Wolf Shrinkage (α)', 'Regularizes noisy sample covariance matrices toward a structured target so portfolio optimization does not overfit'],
              ['Sharpe Ratio', 'Excess annualized return (Return − Risk-Free Rate) divided by annualized portfolio volatility'],
              ['TreeSHAP', 'Exact game-theoretic feature attribution explaining how much each indicator pushed XGBoost up or down on the current bar'],
            ],
          },
        ],
      },
    ],
  },
]
