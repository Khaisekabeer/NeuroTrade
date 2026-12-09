## Summary
<!-- Concise explanation of what changed and why. -->

## Type of Change
- [ ] `feat` — New feature (minor SemVer bump)
- [ ] `fix` — Bug fix (patch SemVer bump)
- [ ] `perf` / `refactor` — Performance or code structure improvement
- [ ] `docs` / `ci` / `chore` — Documentation, CI/CD, or maintenance
- [ ] `BREAKING CHANGE` — Incompatible API, schema, or execution change (major SemVer bump)

## Trading, Risk & Quant Impact
- [ ] Touches order execution / ACID settlement (`backend/services/trade/engine.py`)
- [ ] Touches AI agents / LLM routing (`backend/services/trade/agents/`)
- [ ] Touches ML features, targets, or model registry (`backend/services/ml/`)
- [ ] Touches Portfolio Optimizer or Strategy Studio (`backend/services/portfolio/`, `strategies/`)
- [ ] Touches database schema (`backend/shared/database.py`, `supabase_schema.sql`)

<!-- If touching ML or execution logic, include out-of-sample metrics / fee-adjusted backtest deltas below: -->

## Verification Checklist
- [ ] `npm run release:check` passes (version manifests synchronized)
- [ ] `npm run test:acid` passes (ACID execution & exit protection)
- [ ] `npm run test:portfolio` passes (dynamic portfolio optimizer)
- [ ] `npm run test:ml` passes (ML pipeline & leak-free splits)
- [ ] `npx --prefix frontend tsc --noEmit` passes with 0 errors
- [ ] Confirmed zero `.env`, `.master.key`, API keys, or local `.db` files are staged
