# Changelog

All notable changes to **NeuroTrade** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Full version control, SemVer release automation (`scripts/release.mjs`), Git hooks (`.githooks/`), and GitHub Actions CI/CD + Continuous Training workflows (`.github/workflows/`).
- Dedicated platform documentation portal at `/docs` with instant search (`Ctrl+K`), copyable code blocks, REST API reference, and editable user playbook.

### Changed
- Dynamic multi-source Portfolio Optimizer fetching all baskets, live symbol search, benchmarks, and Treasury risk-free yields live from global markets and connected CCXT exchanges (zero hardcoded tickers or presets).
- Removed the default 60-call daily Gemini threshold (`LLM_DAILY_CALL_BUDGET=0`, unlimited by default) and added native Ollama (`llama3.2`) agent tool selection with automatic model tag resolution.

### Fixed
- Eliminated premature `orchestrator flatten` closes on neutral `FLAT` signals that were closing positions in fee losses.
- Added automatic Breakeven lock (`+0.85R`, fee-buffered) and peak-tracking Trailing Stop (`+1.25R`, `0.55R` trail) using live ticker prices instead of stale pre-entry candle wicks.

## [2.3.0] - 2026-12-09

### Added
- 5-domain FastAPI microservice architecture (`trade`, `ml`, `portfolio`, `strategies`, `settings`) with standalone ASGI entrypoints and Docker Compose `--profile microservices`.
- ACID execution engine with single-transaction SQLite WAL commits, idempotent `clientOrderId`, realistic bid/ask fills, and Supabase 3NF cloud sync.
- Multi-timeframe XGBoost + PyTorch LSTM ensemble with TreeSHAP and 32-bar LSTM layer attribution.
- AST-sandboxed Python Strategy Studio with fee-adjusted backtesting.
- Fernet AES-encrypted exchange credential vault and live API telemetry monitor.
