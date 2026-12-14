# Project Progress

Antigravity must update this file after every meaningful work session.

## Current status
- Phase: Milestone 0.5 complete (ready for Milestone 1 review)
- Current milestone: Milestone 0.5 — Environment, LLM Gateway and Database Connectivity (Completed)
- Last updated: 2026-12-14
- Current git commit: main (linked to origin: https://github.com/GouravSharma26/CareOps-AI.git)

## Completed
- [x] Repository inspected
- [x] Project skeleton
- [x] CI skeleton
- [x] Secure environment config & secret redaction (Milestone 0.5)
- [x] LLM gateway (`fake`, `gemini`, `groq`) & connectivity verified (Milestone 0.5)
- [x] SQLAlchemy 2 + psycopg 3 connectivity verified for local PG & Neon (Milestone 0.5)
- [ ] Synthetic data model
- [ ] Core API
- [ ] Deterministic candidate matching
- [ ] Compliance engine
- [ ] Optimization solver
- [ ] LangGraph workflow
- [ ] Communication simulator
- [ ] Human approval
- [ ] Assignment transaction
- [ ] Recovery/resume
- [ ] Dashboard
- [ ] Evaluation framework
- [ ] Adaptive orchestration
- [ ] Deployment and observability

## Current blockers
- `gemini-3.8-flash` experienced upstream `503`/`504` high demand; initial primary model updated to verified `gemini-3.5-flash-lite` with `GEMINI_MAX_RETRIES=3` and automatic Groq failover (`openai/gpt-oss-20b`) gated by `GROQ_FREE_TIER_VERIFIED` when `LLM_ALLOW_PAID_USAGE=false`.

## Human decisions pending
- Confirm Groq free-tier status for `openai/gpt-oss-20b` in your Groq Console (`GROQ_FREE_TIER_VERIFIED=true` in `.env`) before enabling live Groq failover in non-mocked runs, and confirm authorization for Milestone 1.

## Latest test results
- `.\.venv\Scripts\ruff.exe check backend` -> passed (0 errors).
- `.\.venv\Scripts\ruff.exe format --check backend` -> passed (39 files formatted).
- `.\.venv\Scripts\mypy.exe backend/app` -> passed (0 issues in 33 source files).
- `.\.venv\Scripts\pytest.exe backend/tests -v` -> 44 passed, 1 skipped (opt-in live DB test).
- Live checks: Local Docker PostgreSQL `SELECT 1` -> ok (`2198ms`); Neon PostgreSQL `SELECT 1` (SSL) -> ok (`6739ms`); Gemini `gemini-3.5-flash-lite` structured call -> ok (`4374ms`); Groq `openai/gpt-oss-20b` structured call -> ok (`535ms`).

## Next action
Review Milestone 0.5 report and authorize **Milestone 1 — SQLAlchemy domain models, Alembic migrations, and synthetic data pipeline**.
