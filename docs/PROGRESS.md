# Project Progress

Antigravity must update this file after every meaningful work session.

## Current status
- Phase: Milestone 5.1 — Strict Acceptance Guardrail, Clarification Consistency & Privacy Hardening (Verified & Pushed)
- Current milestone: Milestone 5.1 — Strict `det_intent != "ACCEPT"` guardrail, `clarification_pending` (`0011`), `POST /offers/{id}/resolve-clarification`, & `sanitize_simulator_text`
- Last updated: 2026-12-16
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
- [x] Google OR-Tools CP-SAT two-pass lexicographic solver (`Pass 1` weighted coverage -> `Pass 2` soft cost) & combined existing+proposed consecutive-arc travel (`CPSATScheduler` + `GreedyScheduler` merged sequence validator + `batch_mode` separation in `SchedulingService`) + `0006`/`0007` hardened proposals (`uq_sched_rec_one_active_per_shift`, `Agency FOR SHARE -> Shift FOR UPDATE` locking, full `scheduling_policy_fingerprint`, agency settings superseding on `PATCH /agencies/me`)
- [x] Paired Greedy vs OR-Tools evaluation harness with merged fixed+selected sequential compliance validator (`count_merged_sequence_violations`), multi-stop travel stress, and 50-seed multi-scenario suite (`--multi-seed 50`)
- [x] LangGraph workflow & reliability hardening (`StateGraph` Shift Monitor -> Caregiver Matching -> Compliance -> Scheduling Optimization, `PostgresSaver` checkpoints, migrations `0008` & `0009`, transactional `WorkflowOutbox`, durable per-node idempotency + failed task tracking + `source_workflow_id` deduplication, non-blocking `pg_try_advisory_lock` + `/workflows/{id}/resume`, Shift Monitor reason privacy categorization, composite tenant FKs on `workflows`)
- [x] Communication simulator & 5.1 hardening (Milestone 5 at `e0815f5`; Milestone 5.1 hardening: strict `det_intent != "ACCEPT"` guardrail blocking LLM `ACCEPT` for `UNCLEAR`/`CONDITIONAL`/`QUESTION`/`REJECT`, forward migration `0011` `clarification_pending` + `POST /offers/{id}/resolve-clarification` + `409 CLARIFICATION_REQUIRED` dispatch gate, and `sanitize_simulator_text` redacting phones/emails/SSNs/addresses/names/health details before LLM prompts, DB storage, traces, & API serialization)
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
- Authorize starting **Milestone 6 — Human approval and assignment** (retaining the two Milestone 4.1 P2 backlog items deferred as agreed).
- Confirm Groq free-tier status for `openai/gpt-oss-20b` (`GROQ_FREE_TIER_VERIFIED=true`) before live Groq failover, and approve when/if Alembic migrations should be applied to Neon.

## Latest test results
- `.\.venv\Scripts\alembic.exe -c backend/alembic.ini check` -> passed (`No new upgrade operations detected` at head `0011`; `0010 <-> 0011` downgrade/upgrade/re-upgrade verified cleanly against local Docker `careops-postgres`; `0001`–`0010` untouched).
- `.\.venv\Scripts\ruff.exe check backend` -> passed (`All checks passed!`).
- `.\.venv\Scripts\ruff.exe format --check backend` -> passed (`167 files already formatted`).
- `.\.venv\Scripts\mypy.exe backend/app` -> passed (`Success: no issues found in 139 source files`).
- `.\.venv\Scripts\pytest.exe backend/tests -v` -> **`129 passed, 1 skipped`** in `261.59s (0:04:21)` (opt-in `test_live_local_and_neon_connectivity` skipped; `test_communication_unit.py` 10/10 passed; `test_postgres_offers_integration.py` 5/5 passed).
- Frontend checks (`cd frontend; npm run typecheck; npm run lint; npm test; npm run build`) -> all passed (`3 passed` Vitest tests, Vite production bundle built in `723ms`).

## Next action
Await GitHub Actions CI confirmation on Milestone 5.1 commit and authorization to begin **Milestone 6 — Human approval and assignment**.
