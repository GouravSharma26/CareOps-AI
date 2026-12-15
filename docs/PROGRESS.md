# Project Progress

Antigravity must update this file after every meaningful work session.

## Current status
- Phase: Milestone 3.1 — Scheduling Correctness Hardening complete (awaiting independent review)
- Current milestone: Milestone 3.1 — Scheduling Correctness Hardening (Completed locally, unpushed)
- Last updated: 2026-12-15
- Current git commit: `3566823` (`main`, linked to `origin`: https://github.com/GouravSharma26/CareOps-AI.git) + local Milestone 3.1 changes

## Completed
- [x] Repository inspected
- [x] Project skeleton
- [x] CI skeleton
- [x] Secure environment config & secret redaction (Milestone 0.5)
- [x] LLM gateway (`fake`, `gemini`, `groq`) & connectivity verified (Milestone 0.5)
- [x] SQLAlchemy 2 + psycopg 3 connectivity verified for local PG & Neon (Milestone 0.5)
- [x] Synthetic data model & append-only audit protection (`0001`, `0002`, `0003` triggers, `SeedRun`, `small`/`eval` seed CLI)
- [x] Core operational APIs & Milestone 2.1 security audit (`0004`)
- [x] Deterministic candidate matching (`CandidateRetrievalEngine`, SQL coarse pre-filters + per-shift historical continuity `<= shift.start_at` + nullable empty-set recall)
- [x] Deterministic compliance engine (9 hard rules incl. DST-aware Monday 00:00 split-week hours and directional sequential inter-shift travel)
- [x] Google OR-Tools CP-SAT optimization solver + Greedy baseline + `0006` hardened proposals (`uq_sched_rec_one_active_per_shift`, `FOR UPDATE` serialization, `shift.version` + `credential_policy_hash` checks, separated `solver_termination_status` vs `coverage_outcome`)
- [x] Paired Greedy vs OR-Tools evaluation harness + 50-seed multi-scenario suite (`--multi-seed 50`)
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
- None for local development. Neon schema migration intentionally deferred (`0001`–`0006` not applied to Neon) pending human approval. Cross-site `SameSite=None` browser cookies between Pages/Render remain unverified on deployed public domains.

## Human decisions pending
- Review Milestone 3.1 diff, mathematical changes, and test results, then authorize commit/push and **Milestone 4 — Multi-agent orchestration (LangGraph)**.
- Confirm Groq free-tier status for `openai/gpt-oss-20b` (`GROQ_FREE_TIER_VERIFIED=true`) before live Groq failover, and approve when/if Alembic migrations should be applied to Neon.

## Latest test results
- `.\.venv\Scripts\alembic.exe -c backend/alembic.ini check` -> passed (`No new upgrade operations detected`, at revision `0006`; `0005 <-> 0006` and `0004 <-> 0006` verified).
- `.\.venv\Scripts\ruff.exe check backend` -> passed (`All checks passed!`).
- `.\.venv\Scripts\ruff.exe format --check backend` -> passed (`132 files already formatted`).
- `.\.venv\Scripts\mypy.exe backend/app` -> passed (`Success: no issues found in 113 source files`).
- `.\.venv\Scripts\pytest.exe backend/tests -v` -> **`96 passed, 1 skipped`** (opt-in live Neon check `test_live_local_and_neon_connectivity`), covering all Milestone 0–3.1 unit & PostgreSQL concurrency/freshness/integration tests.
- 50-seed multi-scenario benchmark (`python -m app.evaluation.run_benchmark --profile eval --seed 42 --include-stress --multi-seed 50`) -> checksum `376ce4b7e4c575b089f597d280dc2c36233da8db793c3f906c489438bdc54037`: CP-SAT `OPTIMAL: 50/50`, `36` strict wins, `14` ties, `0` losses vs Greedy (`0` compliance violations both; mean fill rate `0.9687` vs `0.94`; mean objective `322440.0` vs `603810.0`).
- Frontend checks (`cd frontend; npm run typecheck; npm run lint; npm test; npm run build`) -> all passed (`3 passed` Vitest tests, Vite production bundle built).
- Docker Compose (`docker compose build` + `docker compose up -d --force-recreate`) -> all 4 services healthy (`careops-postgres`, `careops-redis`, `careops-api`, `careops-frontend`); container Alembic `0006 (head)` verified; live API health (`200`), frontend (`200`), `/candidates` (`9` rules), `/recommendations` (`OPTIMAL`/`full`), `/optimize-batch` (`OPTIMAL`/`full`), and `/benchmark` (`0` violations, `1.0` recall) verified.

## Next action
Await independent review of Milestone 3.1 before committing/pushing or starting **Milestone 4 — Multi-agent orchestration (LangGraph)**.
