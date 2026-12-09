-- =============================================================================
-- NeuroTrade Pro — 3NF Normalized PostgreSQL Schema for Supabase
-- Run this once in: Supabase Dashboard -> SQL Editor -> New Query -> Run
-- =============================================================================

-- 1. Exchange Master Catalog (3NF reference table)
create table if not exists public.exchanges (
  code              text primary key,
  name              text not null,
  supports_spot     boolean not null default true,
  supports_futures  boolean not null default false,
  supports_shorting boolean not null default false,
  default_maker_bps numeric not null default 2.0,
  default_taker_bps numeric not null default 6.0,
  created_at        timestamptz not null default now()
);

-- 2. Encrypted Exchange / Broker Credentials (AES/Fernet encrypted at app layer)
-- NOTE: Never store raw wallet seed phrases. Store trade-only API keys only.
create table if not exists public.exchange_credentials (
  id             text primary key,
  exchange_code  text not null references public.exchanges(code) on delete cascade,
  label          text not null,
  environment    text not null default 'paper' check (environment in ('paper', 'demo', 'live')),
  api_key_enc    text not null default '',
  api_secret_enc text not null default '',
  passphrase_enc text not null default '',
  key_masked     text not null default 'not-set',
  is_active      boolean not null default false,
  created_at     timestamptz not null default now()
);

-- 3. Canonical Asset Catalog (Crypto, NSE Equities, US Equities, ETFs)
create table if not exists public.assets (
  canonical_symbol text primary key,
  asset_class      text not null default 'crypto' check (asset_class in ('crypto', 'equity_in', 'equity_us', 'etf')),
  sector           text not null default 'General',
  yf_ticker        text not null,
  quote_currency   text not null default 'USDT'
);

-- 4. Portfolios (Single source of truth for capital, risk limits & market mode)
create table if not exists public.portfolios (
  id                 text primary key,
  name               text not null default 'Main Paper Portfolio',
  mode               text not null default 'paper' check (mode in ('paper', 'live')),
  product            text not null default 'futures' check (product in ('spot', 'futures')),
  margin_mode        text not null default 'isolated' check (margin_mode in ('isolated', 'cross')),
  leverage           numeric not null default 3.0,
  starting_capital   numeric not null default 100000.0,
  cash_balance       numeric not null default 100000.0,
  peak_equity        numeric not null default 100000.0,
  realized_pnl       numeric not null default 0.0,
  max_risk_per_trade numeric not null default 0.02,
  max_total_exposure numeric not null default 0.60,
  max_drawdown       numeric not null default 0.15,
  leverage_cap       numeric not null default 5.0,
  updated_at         timestamptz not null default now()
);

-- 5. Positions (Active & historical positions normalized per portfolio)
create table if not exists public.positions (
  id           text primary key,
  portfolio_id text not null references public.portfolios(id) on delete cascade,
  symbol       text not null,
  side         text not null check (side in ('LONG', 'SHORT')),
  qty          numeric not null,
  entry_price  numeric not null,
  stop_loss    numeric not null default 0,
  take_profit  numeric not null default 0,
  product      text not null default 'futures',
  leverage     numeric not null default 1.0,
  confidence   numeric not null default 0.5,
  status       text not null default 'OPEN' check (status in ('OPEN', 'CLOSED')),
  opened_at    bigint not null,
  closed_at    bigint
);

-- 6. Trades Ledger (Immutable open/close execution records)
create table if not exists public.trades (
  id           text primary key,
  portfolio_id text not null references public.portfolios(id) on delete cascade,
  symbol       text not null,
  side         text not null check (side in ('LONG', 'SHORT')),
  qty          numeric not null,
  entry_price  numeric not null,
  exit_price   numeric,
  status       text not null check (status in ('OPEN', 'CLOSED')),
  pnl          numeric,
  pnl_pct      numeric,
  confidence   numeric not null default 0.5,
  stop_loss    numeric not null default 0,
  take_profit  numeric not null default 0,
  rationale    text not null default '',
  opened_at    bigint not null,
  closed_at    bigint
);

-- 7. Explainable Decision Cycles
create table if not exists public.decision_cycles (
  id           text primary key,
  portfolio_id text not null references public.portfolios(id) on delete cascade,
  cycle_num    integer not null,
  symbol       text not null,
  signal       text not null check (signal in ('LONG', 'SHORT', 'FLAT', 'HOLD')),
  confidence   numeric not null,
  price        numeric not null,
  rationale    text not null default '',
  created_at   bigint not null
);

-- 8. Per-Agent Explainable Signals (1:N child of decision_cycles)
create table if not exists public.agent_signals (
  id                text primary key,
  decision_cycle_id text not null references public.decision_cycles(id) on delete cascade,
  agent_name        text not null,
  signal            text not null,
  raw_score         numeric not null default 0,
  confidence        numeric not null default 0,
  metrics_json      text not null default '{}',
  rationale         text not null default ''
);

-- 9. Portfolio Optimizations (Yahoo Finance universal optimizer runs)
create table if not exists public.portfolio_optimizations (
  id               text primary key,
  portfolio_id     text not null references public.portfolios(id) on delete cascade,
  method           text not null,
  lookback_period  text not null,
  capital          numeric not null,
  expected_return  numeric not null,
  expected_vol     numeric not null,
  sharpe_ratio     numeric not null,
  max_drawdown     numeric not null,
  benchmark_symbol text not null default '',
  explanation_text text not null default '',
  created_at       bigint not null
);

-- 10. Per-Asset Optimization Weights (1:N child of portfolio_optimizations)
create table if not exists public.optimization_weights (
  id                text primary key,
  optimization_id   text not null references public.portfolio_optimizations(id) on delete cascade,
  symbol            text not null,
  target_weight     numeric not null,
  allocated_amount  numeric not null,
  annual_return     numeric not null,
  annual_vol        numeric not null,
  risk_contribution numeric not null,
  reason            text not null default ''
);

-- 11. Custom Python Strategies (Strategy Studio)
create table if not exists public.strategies (
  id              text primary key,
  name            text not null,
  description     text not null default '',
  code_python     text not null,
  symbol          text not null default 'BTC/USDT',
  timeframe       text not null default '1h',
  is_active       boolean not null default false,
  last_sharpe     numeric,
  last_return_pct numeric,
  last_max_dd_pct numeric,
  last_trades     integer,
  updated_at      bigint not null
);

-- Indexes for fast dashboard queries
create index if not exists idx_positions_portfolio_status on public.positions(portfolio_id, status);
create index if not exists idx_trades_portfolio_opened on public.trades(portfolio_id, opened_at desc);
create index if not exists idx_decisions_portfolio_created on public.decision_cycles(portfolio_id, created_at desc);
create index if not exists idx_agent_signals_cycle on public.agent_signals(decision_cycle_id);
create index if not exists idx_opt_weights_opt on public.optimization_weights(optimization_id);

-- Seed master exchanges & default portfolio
insert into public.exchanges (code, name, supports_spot, supports_futures, supports_shorting, default_maker_bps, default_taker_bps)
values
  ('bitget', 'Bitget Exchange', true, true, true, 2.0, 6.0),
  ('binance', 'Binance Exchange', true, true, true, 2.0, 5.0),
  ('bybit', 'Bybit Exchange', true, true, true, 2.0, 5.5),
  ('yfinance_paper', 'Yahoo Finance (Stocks & Crypto Paper)', true, false, false, 0.0, 10.0),
  ('zerodha', 'Zerodha Kite (NSE India)', true, true, true, 3.0, 15.0)
on conflict (code) do nothing;

insert into public.portfolios (id, name, mode, product, margin_mode, leverage, starting_capital, cash_balance, peak_equity)
values ('default', 'NeuroTrade Primary Paper Portfolio', 'paper', 'futures', 'isolated', 3.0, 100000.0, 100000.0, 100000.0)
on conflict (id) do nothing;
