# Project Progress

Antigravity must update this file after every meaningful work session.

## Current status
- Phase: Milestone 2 complete (ready for Milestone 3 — Scheduling intelligence)
- Current milestone: Milestone 2 — Core Operational APIs (Completed)
- Last updated: 2026-12-14
- Current git commit: main (linked to origin: https://github.com/GouravSharma26/CareOps-AI.git)

## Completed
- [x] Repository inspected
- [x] Project skeleton
- [x] CI skeleton
- [x] Secure environment config & secret redaction (Milestone 0.5)
- [x] LLM gateway (`fake`, `gemini`, `groq`) & connectivity verified (Milestone 0.5)
- [x] SQLAlchemy 2 + psycopg 3 connectivity verified for local PG & Neon (Milestone 0.5)
- [x] Synthetic data model & append-only audit protection (`0001`, `0002`, `0003` triggers, `SeedRun`, `small`/`eval` seed CLI)
- [x] Core operational APIs, Argon2id/JWT session auth, RBAC (`admin`, `coordinator`, `researcher`), optimistic concurrency, transactional cancellation idempotency, `bootstrap-admin` CLI, and minimal React auth shell (`0004`)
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
- None for local development. Neon schema migration intentionally deferred pending human approval of migration plan.

## Human decisions pending
- Confirm Groq free-tier status for `openai/gpt-oss-20b` (`GROQ_FREE_TIER_VERIFIED=true`) before live Groq failover.
- Authorize **Milestone 3 — Scheduling intelligence** (matching, deterministic compliance, and OR-Tools solver) and approve when/if Alembic migrations should be applied to Neon.

## Latest test results
- `.\.venv\Scripts\alembic.exe -c backend/alembic.ini check` -> passed (`No new upgrade operations detected`, at revision `0004`).
- `.\.venv\Scripts\ruff.exe check backend` -> passed (`All checks passed!`).
- `.\.venv\Scripts\ruff.exe format --check backend` -> passed (`112 files already formatted`).
- `.\.venv\Scripts\mypy.exe backend/app` -> passed (`0 issues in 97 source files`).
- `.\.venv\Scripts\pytest.exe backend/tests -v` -> 69 passed, 1 skipped (opt-in live Neon/local DB check), covering unit auth/OpenAPI tests and PostgreSQL integration tests (auth sessions, revocation, `429` rate limits, RBAC, tenant isolation, optimistic concurrency `409`, concurrent idempotent cancellation, archival, and rollback).
- Frontend checks (`cd frontend; npm run typecheck; npm run lint; npm run test; npm run build`) -> all passed (`3 passed` Vitest tests, Vite production bundle built).
- Docker Compose (`docker compose up -d --build`) -> `careops-postgres`, `careops-redis`, `careops-api`, and `careops-frontend` running healthy.

## Next action
Proceed to **Milestone 3 — Scheduling intelligence** (deterministic candidate matching, credential/skill/availability/work-hour compliance rules, and Google OR-Tools scheduling optimization).
