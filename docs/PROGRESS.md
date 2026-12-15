# Project Progress

Antigravity must update this file after every meaningful work session.

## Current status
- Phase: Milestone 3.2.1 — Existing + Proposed Sequential Travel Correctness
- Current milestone: Milestone 3.2.1 — Existing + Proposed Sequential Travel Correctness
- Last updated: 2026-12-15
- Current git branch: `main` (linked to `origin`: https://github.com/GouravSharma26/CareOps-AI.git)

## Completed
- [x] Repository inspected
- [x] Project skeleton
- [x] CI skeleton
- [x] Secure environment config & secret redaction (Milestone 0.5)
- [x] LLM gateway (`fake`, `gemini`, `groq`) & connectivity verified (Milestone 0.5)
- [x] SQLAlchemy 2 + psycopg 3 connectivity verified for local PG & Neon (Milestone 0.5)
- [x] Synthetic data model & append-only audit protection (`0001`, `0002`, `0003` triggers, `SeedRun`, `small`/`eval` seed CLI)
- [x] Core operational APIs & Milestone 2.1 security audit (`0004`)
- [x] Deterministic candidate matching (`CandidateRetrievalEngine`, SQL coarse pre-filters + cross-week `ROW_NUMBER()` nearest prior/next sequential-travel CTE + per-shift historical continuity `<= shift.start_at` + nullable empty-set recall)
- [x] Deterministic compliance engine (9 hard rules incl. DST-aware Monday 00:00 split-week hours and directional sequential inter-shift travel)
- [x] Google OR-Tools CP-SAT two-pass lexicographic solver (`Pass 1` weighted coverage -> `Pass 2` soft cost) & combined existing+proposed consecutive-arc travel (`CPSATScheduler` + `GreedyScheduler` merged sequence validator + `batch_mode` separation in `SchedulingService`, Milestone 3.2.1 locally ready for review) + `0006`/`0007` hardened proposals (`uq_sched_rec_one_active_per_shift`, `Agency FOR SHARE -> Shift FOR UPDATE` locking, full `scheduling_policy_fingerprint`, agency settings superseding on `PATCH /agencies/me`)
- [x] Paired Greedy vs OR-Tools evaluation harness with merged fixed+selected sequential compliance validator (`count_merged_sequence_violations`), multi-stop travel stress, and 50-seed multi-scenario suite (`--multi-seed 50`)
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
- None for local development. Neon schema migration intentionally deferred (`0001`–`0007` not applied to Neon) pending human approval. Cross-site `SameSite=None` browser cookies between Pages/Render remain unverified on deployed public domains.

## Human decisions pending
- Authorize **Milestone 4 — Multi-agent orchestration (LangGraph)**.
- Confirm Groq free-tier status for `openai/gpt-oss-20b` (`GROQ_FREE_TIER_VERIFIED=true`) before live Groq failover, and approve when/if Alembic migrations should be applied to Neon.

## Latest test results
- `.\.venv\Scripts\alembic.exe -c backend/alembic.ini check` -> passed (`No new upgrade operations detected`, at revision `0007`; `0001`–`0007` untouched).
- `.\.venv\Scripts\ruff.exe check backend` -> passed (`All checks passed!`).
- `.\.venv\Scripts\ruff.exe format --check backend` -> passed (`133 files already formatted`).
- `.\.venv\Scripts\mypy.exe backend/app` -> passed (`Success: no issues found in 113 source files`).
- `.\.venv\Scripts\pytest.exe backend/tests -v` -> **`103 passed, 1 skipped`** (opt-in live Neon check `test_live_local_and_neon_connectivity`), covering all Milestone 0–3.2 unit & PostgreSQL integration tests plus Milestone 3.2.1 `A->B->C->D` bridged-chain & `B->E_fixed->C` unit and PostgreSQL regression tests.
- Multi-stop & 50-seed benchmark (`python -m app.evaluation.run_benchmark --profile eval --seed 42 --include-stress --multi-seed 50`) -> `eval` (`1.0` fill, `15/15`, CP-SAT `OPTIMAL` `15400` / `48.574 ms` vs Greedy `15800` / `3.019 ms`, `0` violations), `multi-stop-travel-stress-v1` (`3/3` fill, `0` violations for both), `contention-stress-v1` (CP-SAT `1.0` vs Greedy `0.5`), and `50`-seed suite (`m3.1-multi-seed-v1`, checksum `376ce4b7e4c575b089f597d280dc2c36233da8db793c3f906c489438bdc54037`, CP-SAT `OPTIMAL: 50/50`, `36` wins, `14` ties, `0` losses, `0` violations across merged sequences).
- Frontend checks (`cd frontend; npm run typecheck; npm run lint; npm test; npm run build`) -> all passed (`3 passed` Vitest tests, Vite production bundle built).

## Next action
Await authorization to start **Milestone 4 — Multi-agent orchestration (LangGraph)**.
