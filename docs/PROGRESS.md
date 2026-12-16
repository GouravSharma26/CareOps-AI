# Project Progress

Antigravity must update this file after every meaningful work session.

## Current status
- Phase: Milestone 5.1.3 — Negative-Polarity Idiom Handling & Strict Conservative Acceptance (Verified Locally; Unpushed for Independent Review)
- Current milestone: Milestone 5.1.3 — Standalone positive idiom normalization (`_POSITIVE_POLARITY_IDIOM_RE`) preserving `_ACCEPT_ALLOWED_WORDS`, declines, contradictions, & conditionals
- Last updated: 2026-12-16
- Current git branch: `main` (linked to `origin`: https://github.com/GouravSharma26/CareOps-AI.git; ahead of `c7db8da`, unpushed for independent review)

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
- [x] Google OR-Tools CP-SAT two-pass lexicographic solver (`Pass 1` weighted coverage -> `Pass 2` soft cost) & combined existing+proposed consecutive-arc travel (`CPSATScheduler` + `GreedyScheduler` merged sequence validator + `batch_mode` separation in `SchedulingService`) + `0006`/`0007` hardened proposals (`uq_sched_rec_one_active_per_shift`, `Agency FOR SHARE -> Shift FOR UPDATE` locking, full `scheduling_policy_fingerprint`, agency settings superseding on `PATCH /agencies/me`)
- [x] Paired Greedy vs OR-Tools evaluation harness with merged fixed+selected sequential compliance validator (`count_merged_sequence_violations`), multi-stop travel stress, and 50-seed multi-scenario suite (`--multi-seed 50`)
- [x] LangGraph workflow & reliability hardening (`StateGraph` Shift Monitor -> Caregiver Matching -> Compliance -> Scheduling Optimization, `PostgresSaver` checkpoints, migrations `0008` & `0009`, transactional `WorkflowOutbox`, durable per-node idempotency + failed task tracking + `source_workflow_id` deduplication, non-blocking `pg_try_advisory_lock` + `/workflows/{id}/resume`, Shift Monitor reason privacy categorization, composite tenant FKs on `workflows`)
- [x] Communication simulator & 5.1 / 5.1.1 / 5.1.2 / 5.1.3 hardening (Milestone 5 `e0815f5`, M5.1 `756956f`, M5.1.1 `be07fa5`, M5.1.2 `c7db8da`, M5.1.3 verified locally: normalizes bounded positive-polarity idioms like `"no problem"`/`"no worries"`/`"no issue"`/`"not a problem"` before negation checks without loosening `_ACCEPT_ALLOWED_WORDS`, distinguishing full-shift acceptance from standalone idioms (`UNCLEAR`), partial idioms (`CONDITIONAL`), genuine declines (`REJECT`), and contradictions (`UNCLEAR`))
- [ ] Human approval (Milestone 6)
- [ ] Assignment transaction (Milestone 6)
- [ ] Recovery/resume extensions
- [ ] Dashboard
- [ ] Evaluation framework
- [ ] Adaptive orchestration
- [ ] Deployment and observability

## Current blockers
- None for local development. Neon schema migration intentionally deferred (`0001`–`0011` not applied to Neon) pending human approval. Cross-site `SameSite=None` browser cookies between Pages/Render remain unverified on deployed public domains.

## Human decisions pending
- Independently review M5.1.3 commit and authorize pushing to `origin/main` and beginning **Milestone 6 — Human approval and assignment** (retaining the two Milestone 4.1 P2 backlog items deferred as agreed).
- Confirm Groq free-tier status for `openai/gpt-oss-20b` (`GROQ_FREE_TIER_VERIFIED=true`) before live Groq failover, and approve when/if Alembic migrations should be applied to Neon.

## Latest test results
- `.\.venv\Scripts\alembic.exe -c backend/alembic.ini check` -> passed (`No new upgrade operations detected` at head `0011`; `0001`–`0011` untouched).
- `.\.venv\Scripts\ruff.exe check backend` -> passed (`All checks passed!`).
- `.\.venv\Scripts\ruff.exe format --check backend` -> passed (`167 files already formatted`).
- `.\.venv\Scripts\mypy.exe backend/app` -> passed (`Success: no issues found in 139 source files`).
- `.\.venv\Scripts\pytest.exe backend/tests -v` -> **`134 passed, 1 skipped`** in `286.26s (0:04:46)` (opt-in `test_live_local_and_neon_connectivity` skipped; `test_communication_unit.py` 13/13 passed; `test_postgres_offers_integration.py` 7/7 passed).
- Frontend checks (`cd frontend; npm run typecheck; npm run lint; npm test; npm run build`) -> all passed (`3 passed` Vitest tests, Vite production bundle built in `817ms`).

## Next action
Await independent review of M5.1.3 commit and authorization to push and begin **Milestone 6 — Human approval and assignment**.
