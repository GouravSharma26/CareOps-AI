# Project Progress

Antigravity must update this file after every meaningful work session.

## Current status
- Phase: Milestone 3 — Scheduling Intelligence complete (ready for review & Milestone 4 — Multi-agent orchestration)
- Current milestone: Milestone 3 — Scheduling Intelligence (Completed)
- Last updated: 2026-12-14
- Current git commit: main + local Milestone 3 changes (unpushed; linked to origin: https://github.com/GouravSharma26/CareOps-AI.git)

## Completed
- [x] Repository inspected
- [x] Project skeleton
- [x] CI skeleton
- [x] Secure environment config & secret redaction (Milestone 0.5)
- [x] LLM gateway (`fake`, `gemini`, `groq`) & connectivity verified (Milestone 0.5)
- [x] SQLAlchemy 2 + psycopg 3 connectivity verified for local PG & Neon (Milestone 0.5)
- [x] Synthetic data model & append-only audit protection (`0001`, `0002`, `0003` triggers, `SeedRun`, `small`/`eval` seed CLI)
- [x] Core operational APIs & Milestone 2.1 security audit (`0004`)
- [x] Deterministic candidate matching (`CandidateRetrievalEngine`, 100% recall vs exhaustive DB scan)
- [x] Deterministic compliance engine (8 hard rules, fail-closed `unknown` rejection, observable `RuleCheckResult` evidence)
- [x] Google OR-Tools CP-SAT optimization solver + Greedy baseline + `SchedulingRecommendation` proposals (`0005`, never auto-confirming assignments)
- [x] Paired Greedy vs OR-Tools evaluation harness (`python -m app.evaluation.run_benchmark`)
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
- None for local development. Neon schema migration intentionally deferred (`0001`–`0005` not applied to Neon) pending human approval. Cross-site `SameSite=None` browser cookies between Pages/Render remain unverified on deployed public domains.

## Human decisions pending
- Review Milestone 3 changes and authorize commit/push and **Milestone 4 — Multi-agent LangGraph orchestration**.
- Confirm Groq free-tier status for `openai/gpt-oss-20b` (`GROQ_FREE_TIER_VERIFIED=true`) before live Groq failover, and approve when/if Alembic migrations should be applied to Neon.

## Latest test results
- `.\.venv\Scripts\alembic.exe -c backend/alembic.ini check` -> passed (`No new upgrade operations detected`, at revision `0005`).
- `.\.venv\Scripts\ruff.exe check backend` -> passed (`All checks passed!`).
- `.\.venv\Scripts\ruff.exe format --check backend` -> passed (`129 files already formatted`).
- `.\.venv\Scripts\mypy.exe backend/app` -> passed (`0 issues in 111 source files`).
- `.\.venv\Scripts\pytest.exe backend/tests -v` -> 89 passed, 1 skipped (opt-in live Neon/local DB check), covering all Milestone 0–3 unit & PostgreSQL integration tests (incl. `test_scheduling_intelligence_unit.py` and `test_postgres_scheduling_integration.py` on dedicated `careops_ai_sched_test`).
- Paired benchmark (`python -m app.evaluation.run_benchmark --profile small/eval --seed 42 --include-stress`): `small` (`1.0` fill rate both; CP-SAT objective `3400` vs Greedy `4400`, stddev `0.0` vs `530.33 bp`), `eval` (`1.0` fill rate both across `15/15` shifts; CP-SAT objective `14600` vs Greedy `14900`), `contention-stress-v1` (CP-SAT `1.0` vs Greedy `0.5` fill rate; `0` violations; `1.0` retrieval recall).
- Frontend checks (`cd frontend; npm run typecheck; npm run lint; npm test; npm run build`) -> all passed (`3 passed` Vitest tests, Vite production bundle built).

## Next action
Await human review of Milestone 3 before committing/pushing or starting **Milestone 4 — Multi-agent orchestration (LangGraph)**.
