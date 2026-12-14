# Project Progress

Antigravity must update this file after every meaningful work session.

## Current status
- Phase: Milestone 2.1 final security audit complete (ready for Milestone 3 — Scheduling intelligence)
- Current milestone: Milestone 2.1 — API Hardening & Security Audit (Completed)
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
- [x] Core operational APIs & Milestone 2.1 security audit: DB-level conditional optimistic updates (`WHERE version = expected_version` across caregivers, availability, shifts, assignments, credentials, users), JWT `iss`/`aud` + dummy Argon2 timing-path verification, `HttpOnly` cookies without raw JWT exposure in browser login JSON, `Origin`/`Referer` + HMAC `X-CSRF-Token` + `Cache-Control: no-store`, bounded LRU IP/account/`TRUSTED_PROXY_IPS` rate limits, SQL `/users` pagination, and Docker stack rebuild (`0004`)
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
- None for local development. Neon schema migration intentionally deferred pending human approval of migration plan. Cross-site `SameSite=None` browser cookies between Pages/Render require deployed-domain verification due to browser privacy controls.

## Human decisions pending
- Confirm Groq free-tier status for `openai/gpt-oss-20b` (`GROQ_FREE_TIER_VERIFIED=true`) before live Groq failover.
- Authorize **Milestone 3 — Scheduling intelligence** (matching, deterministic compliance, and OR-Tools solver) and approve when/if Alembic migrations should be applied to Neon.

## Latest test results
- `.\.venv\Scripts\alembic.exe -c backend/alembic.ini check` -> passed (`No new upgrade operations detected`, at revision `0004`).
- `.\.venv\Scripts\ruff.exe check backend` -> passed (`All checks passed!`).
- `.\.venv\Scripts\ruff.exe format --check backend` -> passed (`112 files already formatted`).
- `.\.venv\Scripts\mypy.exe backend/app` -> passed (`0 issues in 97 source files`).
- `.\.venv\Scripts\pytest.exe backend/tests -v` -> 76 passed, 1 skipped (opt-in live Neon/local DB check), covering all Milestone 0–2.1 unit & PostgreSQL concurrency/security tests.
- Frontend checks (`cd frontend; npm run typecheck; npm run lint; npm run test; npm run build`) -> all passed (`3 passed` Vitest cookie/reload/CSRF/logout/replay tests, Vite production bundle built).
- Docker Compose (`docker compose build` + `docker compose up -d --force-recreate`) -> all 4 services healthy (`careops-postgres`, `careops-redis`, `careops-api`, `careops-frontend`); `alembic current` (`0004 (head)`), live health/readiness (`200`), frontend HTML (`200`), and live cookie/Origin/CSRF/logout smoke check (`200`/`401`) verified.

## Next action
Proceed to **Milestone 3 — Scheduling intelligence** upon human review and authorization.
