# Architecture Decision Records (ADR) Index

Record significant decisions here. Each ADR should include: context, options, decision, rationale, consequences, status, date, and approver if human approval was required.

## ADR-001 — Modular monolith first
**Decision:** Start as a modular monolith with separately runnable API/workers.
**Reason:** Faster iteration and simpler local development while preserving boundaries.
**Revisit when:** Measured scaling or ownership requirements justify service separation.

## ADR-002 — LLMs do not commit authoritative operational state
**Decision:** LLMs may propose and interpret; domain services validate and commit.
**Reason:** Reliability, auditability, and prevention of unsafe side effects.

## ADR-003 — Human approval before assignment
**Decision:** Every assignment requires coordinator approval in MVP.
**Reason:** Consequential operational action and project safety boundary.

## ADR-004 — Synthetic data by default
**Decision:** Use generated synthetic agencies, caregivers, clients, and shifts.
**Reason:** Avoid privacy and compliance risk.

## ADR-005 — OR-Tools for scheduling
**Decision:** Use a deterministic optimization solver for hard/soft scheduling constraints.
**Reason:** LLMs are not reliable constraint solvers and results must be reproducible.

## ADR-006 — LangGraph for stateful orchestration
**Decision:** Use LangGraph unless a human-approved architecture review changes it.
**Reason:** Graph state, conditional routing, persistence, and interrupt/resume support.

## ADR-007 — Milestone 0 Python/Node tooling, quality stack, and local LLM default
**Context:** Milestone 0 requires confirming Python/Node versions, package tooling, lint/format/typecheck/test setup, and safe defaults on a Windows development environment (`Python 3.12.6`, `Node v24.13.0`, `npm 11.6.2`; `uv`/`poetry` not installed).
**Options:**
1. Standard `python -m venv .venv` + `pip` with PEP 621 `pyproject.toml`, `ruff`, `mypy` (strict + Pydantic plugin), `pytest`; frontend `npm` + `vite` + `react` + `typescript` + `eslint` + `vitest`.
2. Require installing `uv` or `poetry` globally first.
**Decision:** Use PEP 621 `pyproject.toml` with `.venv`/`pip`, `ruff`, `mypy`, and `pytest` for backend; `npm`, `vite`, `typescript`, `eslint`, and `vitest` for frontend; default `LLM_PROVIDER=fake` and `SIMULATOR_MODE=true`.
**Rationale:** Zero extra global package-manager prerequisite, standard CI reproducibility (`pip install -e ".[dev]"` and `npm ci`), strict static checks, and zero paid-LLM or external-messaging risk in local development.
**Consequences:** Developers activate `.venv` locally; `.github/workflows/ci.yml` can mirror local commands directly; live LLM providers require explicit human approval before configuration.
**Status:** Accepted (Milestone 0 safe default)
**Date:** 2026-12-14

## ADR-008 — Milestone 0.5 LLM Gateway, Official SDKs, and Dual PostgreSQL/Neon Connectivity
**Context:** Milestone 0.5 required wiring Google Gemini (primary), Groq (secondary/fallback), and Neon PostgreSQL alongside local Docker PostgreSQL without introducing vendor lock-in inside agents or breaking offline CI.
**Options:**
1. Direct SDK calls inside each agent + single `DATABASE_URL`.
2. Centralized `LLMGateway` (`google-genai` + `groq` + `fake` adapters with `SecretStr`, budgets, retry/fallback controls) and `app.infrastructure.db` (`SQLAlchemy 2` + `psycopg 3`, `pool_pre_ping`, SSL detection for Neon, separate `NEON_DATABASE_URL`).
**Decision:** Implement Option 2 with `LLM_FALLBACK_ENABLED=false` and `LLM_ALLOW_PAID_USAGE=false` by default, disabling internal SDK auto-retries so the gateway enforces call budgets deterministically.
**Rationale:** Prevents agents from bypassing timeouts/budgets/secret redaction, keeps CI 100% offline via `FakeLLMProvider`, and preserves independent local Docker PostgreSQL development alongside verified Neon TLS connectivity.
**Consequences:** Agents in Milestone 4+ must depend solely on `LLMGateway`; `NEON_DATABASE_URL` remains opt-in for remote checks locally and `DATABASE_URL` targets Neon in hosted deployments.
**Status:** Accepted (Milestone 0.5)
**Date:** 2026-12-14

## ADR-009 — Gemini 3-Retry Policy and Free-Tier-Gated Groq Failover
**Context:** Live Milestone 0.5 testing showed upstream `503`/`504` demand spikes on `gemini-3.8-flash` while `gemini-3.5-flash-lite` and Groq `openai/gpt-oss-20b` succeeded.
**Options:**
1. Fail immediately on first Gemini busy error or allow hidden SDK retries.
2. Disable SDK auto-retries (`HttpRetryOptions(attempts=1)`, Groq `max_retries=0`) and implement gateway-owned Gemini retries (`GEMINI_MAX_RETRIES=3`, exponential backoff ~1s/2s/4s bounded by workflow deadline), careful `429` quota vs rate-limit classification, and automatic Groq failover gated by `GROQ_FREE_TIER_VERIFIED` when `LLM_ALLOW_PAID_USAGE=false`.
**Decision:** Implement Option 2, using `gemini-3.5-flash-lite` as the initial primary Gemini model and recording per-attempt safe metadata and metrics.
**Rationale:** Handles transient Gemini demand spikes without multiplying SDK/gateway retries, prevents futile retries on exhausted daily quota, avoids unexpected Groq billing unless free allowance is verified, and provides reproducible failover behavior.
**Consequences:** If Groq free allowance is unverified or exhausted while `LLM_ALLOW_PAID_USAGE=false`, `LLMGateway` raises `FALLBACK_UNAVAILABLE` with coordinator notification and workflow resumability metadata rather than making a billable call.
**Status:** Accepted
**Date:** 2026-12-14

## ADR-010 — Composite Agency-Scoped Foreign Keys and PostgreSQL `btree_gist` Overlap Exclusion
**Context:** Milestone 1 requires strict cross-agency tenant isolation, multi-caregiver shift support, duplicate cancellation prevention, and database-level protection against overlapping confirmed caregiver assignments.
**Options:**
1. Enforce cross-agency checks and overlapping-assignment checks only in Python services.
2. Enforce composite `UNIQUE (id, agency_id)` foreign keys across tenant-owned entities, partial unique indexes for active `(shift_id, caregiver_id)` pairs and cancellation events, and a PostgreSQL `EXCLUDE USING gist` constraint (`excl_caregiver_confirmed_overlap`) backed by `btree_gist`.
**Decision:** Implement Option 2 in ORM models and Alembic migration `0001_initial_domain_schema` alongside Pydantic and service-layer validation.
**Rationale:** Prevents cross-tenant linkage, double-booking, and duplicate cancellations even under concurrent transactions or direct database writes, while preserving multi-caregiver shifts and historical cancelled/superseded records.
**Consequences:** PostgreSQL requires the `btree_gist` extension (standard in `postgres:16-alpine` and supported by Neon); integration tests run against real PostgreSQL rather than SQLite alone.
**Status:** Accepted (Milestone 1)
**Date:** 2026-12-14

## ADR-011 — Immutable `ShiftEvent` History, `confirmed/completed` Overlap Guard, and `SeedRun` Provenance
**Context:** Independent Milestone 1 review identified three database-hardening gaps: composite `ON DELETE SET NULL` on `(caregiver_id, agency_id)` conflicted with non-null `agency_id`, ORM/FK cascade on `Shift.events` allowed deleting immutable event history, `excl_caregiver_confirmed_overlap` omitted `'completed'` assignments, and `SeedService` lacked provenance tracking and concurrency serialization.
**Options:**
1. Enforce immutability, completed overlap checks, and seed deduplication only in Python.
2. Add forward migration `0002_preserve_event_history_and_assignment_integrity` changing `shift_events` FKs to `ON DELETE RESTRICT`, removing `Shift.events` delete cascade, updating `excl_caregiver_confirmed_overlap` to `WHERE (status IN ('confirmed', 'completed'))`, adding `'archived'` shift status, and introducing `seed_runs` with `pg_advisory_xact_lock` + conflict-safe inserts + `SeedConflictError`.
**Decision:** Implement Option 2 via forward migration `0002` without rewriting `0001`.
**Rationale:** Enforces audit history retention and historical schedule integrity at the PostgreSQL layer, prevents concurrent seeding races, and rejects silent dataset checksum/parameter drift.
**Consequences:** Caregivers and shifts with `shift_events` must be soft-deactivated (`inactive`, `cancelled`, `archived`) rather than hard-deleted; concurrent seeders safely serialize and preserve existing seed records.
**Status:** Accepted (Milestone 1 hardening)
**Date:** 2026-12-14

## ADR-012 — PostgreSQL Triggers for Append-Only `shift_events` Audit Protection
**Context:** While `ON DELETE RESTRICT` FKs (`0002`) prevented deleting referenced caregivers and shifts, `shift_events` could still be modified via direct `UPDATE` or `DELETE` SQL/ORM operations.
**Options:**
1. Rely solely on repository conventions and Python ORM event hooks.
2. Add forward Alembic migration `0003_enforce_append_only_shift_events` installing PostgreSQL `BEFORE UPDATE` and `BEFORE DELETE` triggers (`prevent_shift_event_mutation()`) alongside an append/read-only `EventRepository`.
**Decision:** Implement Option 2 so PostgreSQL itself rejects any `UPDATE` or `DELETE` on `shift_events` while allowing normal `INSERT`s and preserving `RESTRICT` FKs and caregiver/shift archival.
**Rationale:** Ensures tamper-resistant operational audit trails across ORM, raw SQL, and future migrations/services.
**Consequences:** `shift_events` rows are strictly immutable once inserted; corrections must be recorded as subsequent compensating/audit events.
**Status:** Accepted (Milestone 1.1)
**Date:** 2026-12-14

## ADR-013 — Agency-Scoped JWT/Session Auth, RBAC, Optimistic Concurrency, and HTTP Idempotency
**Context:** Milestone 2 requires authenticated operational APIs connected to PostgreSQL without introducing paid auth providers or trusting client-supplied tenant IDs.
**Options:**
1. Stateless JWTs without session revocation and route-level agency parameters.
2. Short-lived HS256 JWTs (`AUTH_ACCESS_TOKEN_EXPIRE_MINUTES=30`) validated against PostgreSQL `user_sessions`, Argon2id password hashes (`argon2-cffi`), three explicit roles (`admin`, `coordinator`, `researcher`), explicit `bootstrap_admin` CLI provisioning (no public signup/default password), row-locked optimistic `version` checks, and `idempotency_records` + PostgreSQL `pg_advisory_xact_lock` for transactional shift cancellations.
**Decision:** Implement Option 2 in Alembic `0004`, `AuthService`, `OperationalService`, and `CancellationService`.
**Rationale:** Supports immediate session revocation on logout/deactivation, prevents cross-tenant leakage (`404` across agencies), serializes concurrent duplicate cancellation keys cleanly without `500` race failures, and keeps all credentials self-contained and synthetic-friendly.
**Consequences:** Login rate limiting uses an in-process sliding window in Milestone 2; multi-worker production deployments will migrate rate-limit counters to Redis alongside Milestone 7 background workers.
**Status:** Accepted (Milestone 2)
**Date:** 2026-12-14

## ADR-014 — Milestone 2.1 API Hardening (Atomic SQL Version Checks, Cookie/CSRF/Origin Browser Sessions, JWT `iss`/`aud`, & Bounded Rate Limits)
**Context:** Independent security and concurrency audit of Milestone 2 required DB-level conditional `UPDATE ... WHERE version = expected_version`, elimination of browser `sessionStorage` and raw JWT exposure in browser JSON, `Origin` + CSRF checks, JWT `iss`/`aud` claims, constant-path missing-user Argon2 verification, bounded multi-key rate limits with trusted proxy validation, and SQL user pagination.
**Options:**
1. Retain `sessionStorage` tokens and ORM-side version comparisons.
2. Execute atomic conditional SQL `UPDATE ... WHERE id = :id AND agency_id = :agency_id AND version = :expected_version RETURNING *` across all versioned updates (`Caregiver`, `CaregiverAvailability`, `Shift`, `ShiftAssignment`, `Credential`, `User`) with `FOR UPDATE` shift-assignment lock; enforce configurable `iss`/`aud` claims and dummy Argon2 verification on missing-user login paths; move browser sessions to `HttpOnly` cookies (`Secure; SameSite=None` in cross-origin Cloudflare Pages/Render production, `SameSite=Lax` locally), omit `access_token` from browser JSON responses, validate trusted `Origin`/`Referer` + session-bound HMAC `X-CSRF-Token` on cookie mutations, emit `Cache-Control: no-store` on `/auth*` and `/users*`; enforce bounded (`AUTH_RATE_LIMIT_MAX_KEYS`) independent IP/account/combo rate limits with `TRUSTED_PROXY_IPS`; and paginate `/users` in SQL.
**Decision:** Implement Option 2 without requiring new database migrations.
**Rationale:** Prevents lost updates under concurrent PostgreSQL sessions, prevents JS token theft, enforces defense-in-depth CSRF/Origin guarantees, closes user-enumeration/timing oracles, bounds rate-limiter memory against key-rotation DoS, and preserves Bearer API clients cleanly.
**Consequences:** Cross-origin Pages/Render deployments remain subject to browser third-party cookie privacy policies and require real-domain testing before claiming production browser compatibility (or unification under a shared parent domain/BFF).
**Status:** Accepted (Milestone 2.1)
**Date:** 2026-12-14

## ADR-015 — Milestone 3 Deterministic Scheduling Intelligence, Fail-Closed Compliance, & OR-Tools CP-SAT Proposal Engine
**Context:** Milestone 3 requires deterministic caregiver candidate retrieval, strict policy/credential/availability/overlap/hour validation, exact multi-shift optimization via Google OR-Tools CP-SAT, explainable coordinator proposals, and a Greedy baseline benchmark—without hard-coding agent LLM guesses or auto-confirming `shift_assignments`.
**Options:**
1. Heuristic-only greedy scoring or allowing LLM prompts to rank/approve candidates directly without hard CP-SAT guarantees.
2. Separate `CandidateRetrievalEngine` (PostgreSQL pre-filtering + 100%-recall verification), `DeterministicComplianceEngine` (8 hard rules returning explicit `RuleCheckResult` outcomes `pass`/`fail`/`unknown` where `unknown` always rejects eligibility), integer-scaled `CPSATScheduler` (`ortools>=9.11,<10.0`) enforcing coverage, batch interval non-overlap, and agency-timezone Mon–Sun weekly caps jointly with `GreedyScheduler` baseline, and forward migration `0005_add_scheduling_recommendations_and_cred_reqs` (`shift_credential_requirements`, `scheduling_recommendations`).
**Decision:** Implement Option 2 (`docs/SCHEDULING_INTELLIGENCE_SPEC.md`) behind agency-scoped `/api/v1` endpoints (`SchedulingService`), persisting recommendations solely as coordinator-reviewable snapshots (`proposed`/`partial`/`infeasible`/`superseded`).
**Rationale:** Hard compliance invariants can never be relaxed to raise optimization scores, missing/unverified records fail closed deterministically, integer CP-SAT modeling produces exact reproducible global optima and clear trade-off/uncovered explanations, and `shift_assignments` remains protected until explicit human approval (Milestone 6).
**Consequences:** Synthetic region travel uses a deterministic inter-region matrix until real geocoding/routing is approved; multi-shift batch optimization does not yet auto-mutate `shift_assignments` and will connect to LangGraph orchestration and human approval queues in Milestones 4–6.
**Status:** Accepted (Milestone 3)
**Date:** 2026-12-14

## ADR-016 — Milestone 3.1 Scheduling Hardening (Split-Week DST Math, Sequential Travel, Termination Separation, SQL Retrieval, & Atomic Proposals)
**Context:** Independent code review of Milestone 3 identified 6 correctness and concurrency hardening requirements: shifts crossing agency-local Monday 00:00 boundaries, sequential inter-shift travel transfer feasibility, separation of OR-Tools termination statuses (`OPTIMAL`/`FEASIBLE`/`INFEASIBLE`/`UNKNOWN`/`MODEL_INVALID`) from coverage outcomes, database-enforced single active recommendation per shift with version/credential-policy freshness checks, SQL coarse retrieval with pre-shift historical continuity and nullable empty-set recall, and a 50+ seed evaluation suite.
**Options:**
1. Patch boundary logic independently inside compliance and solver loops without schema changes.
2. Introduce reusable `split_interval_by_agency_weeks` (UTC elapsed seconds across local Monday 00:00 boundaries), shared `evaluate_sequential_transfer` / `are_batch_shifts_sequentially_compatible` (rule #9 `SEQUENTIAL_TRAVEL_FEASIBILITY`), explicit `solver_termination_status` vs `coverage_outcome`, PostgreSQL SQL coarse filtering & pre-shift continuity (`<= target_shift.start_at`), nullable recall, and forward migration `0006_harden_scheduling_recommendations` (`uq_sched_rec_one_active_per_shift`, `credential_policy_hash`, `FOR UPDATE` row serialization).
**Decision:** Implement Option 2 while keeping `0001`–`0005` and Neon untouched.
**Rationale:** Eliminates compliance/solver/benchmark divergence on multi-week & DST shifts, guarantees impossible sequential transfers cannot pass, prevents `UNKNOWN`/`MODEL_INVALID` timeouts from reporting false infeasibility, and enforces strict single-active-proposal invariants at the PostgreSQL layer under concurrent requests and batch rollbacks.
**Consequences:** Inter-region transit relies explicitly on the synthetic matrix/overrides (`agency_settings["region_distances"]`) rather than live external routing APIs; clients reading recommendation metadata receive explicit `solver_termination_status`, `coverage_outcome`, and `credential_policy_hash` fields.
**Status:** Accepted (Milestone 3.1)
**Date:** 2026-12-15

## ADR-017 — Milestone 3.2 Final Scheduling Correctness (Cross-Week Neighbor Retrieval, Consecutive Arcs, Full Policy Fingerprint, & Two-Pass Lexicographic CP-SAT)
**Context:** Independent review of Milestone 3.1 (`22e2ab0`) identified four remaining mathematical and freshness correctness issues: shared weekly-bound SQL queries clipped Sunday/next-Monday sequential transfers, pairwise batch travel checks over-constrained multi-stop routes (`A->B->C` with unmapped direct `A->C`), `credential_policy_hash` omitted agency travel/overtime/skill settings, and finite uncovered weights alone cannot unconditionally prevent huge soft bonuses from trading off coverage.
**Options:**
1. Expand weekly SQL query windows and tune large uncovered weights.
2. Add a dedicated `ROW_NUMBER()` PostgreSQL CTE retrieving each candidate's exact nearest prior (`<= target_start`) and following (`>= target_end`) assignments into `adjacent_assignments` while preserving strict calendar-week weekly-hour bounds; replace pairwise batch travel exclusions with exact chronological consecutive-arc inequalities ($x_{i,g} + x_{j,g} - \sum_{m \in M_{i,j}} x_{m,g} \le 1$) + matching Greedy/Benchmark predecessor/successor chain checks; add canonical `scheduling_policy_fingerprint` (`0007`) locked against `Agency FOR SHARE -> Shift FOR UPDATE` with automatic proposal superseding on `PATCH /agencies/me`; and run two-pass lexicographic CP-SAT (Pass 1 weighted coverage -> Pass 2 soft optimization under fixed coverage ceiling).
**Decision:** Implement Option 2 cleanly on top of Milestone 3.1 without modifying `0001`–`0006` or Neon.
**Rationale:** Prevents out-of-week travel blind spots without distorting weekly hours, enables valid multi-stop caregiver itineraries while rejecting true direct infeasibility, closes agency-settings staleness races, and mathematically guarantees maximum urgency-weighted coverage prior to soft trade-offs.
**Consequences:** Future Milestone 6 approval transactions remain mandatory revalidation gates (caregiver status, credentials, skills, availability, and live schedule must still be rechecked under row locks prior to committing `ShiftAssignment`).
**Status:** Accepted (Milestone 3.2)
**Date:** 2026-12-15

## ADR-018 — Milestone 3.2.1 Joint Existing + Proposed Sequential Travel Chain Validation
**Context:** Post-3.2 review identified that `optimize_batch()` still ran independent single-shift sequential travel checks (`SEQUENTIAL_TRAVEL_FEASIBILITY`) before optimization, which pre-rejected valid batch shifts `B` and `C` between fixed existing assignments `A` and `D` (`A -> B -> C -> D`) whenever direct `A -> C` or `B -> D` transfers were unknown or infeasible—preventing CP-SAT from ever constructing the valid bridged itinerary.
**Options:**
1. Disable `SEQUENTIAL_TRAVEL_FEASIBILITY` during batch optimization and rely solely on pairwise checks between proposed shifts.
2. Separate single-shift sequential travel (`batch_mode=False`, kept strict for `inspect_shift_candidates()`, `generate_shift_recommendation()`, and 1-shift calls) from joint multi-shift batch validation (`batch_mode=True` in `optimize_batch()` when `len(target_ids) > 1` and multi-shift benchmarks), while reasoning in `CPSATScheduler`, `GreedyScheduler`, and `evaluate_plan_metrics` over each caregiver's combined chronological schedule of deduplicated fixed `confirmed`/`completed` assignments (`existing_assignments ∪ adjacent_assignments` by `assignment_id`) plus optional proposed batch shifts (`ScheduleNode` ordering).
**Decision:** Implement Option 2 cleanly across compliance, travel helpers, CP-SAT, Greedy, and benchmark evaluation without modifying migrations `0001`–`0007`, Neon, or LLM configs.
**Rationale:** Allows CP-SAT to unlock bridged itineraries like `A_fixed -> B -> C -> D_fixed` and `B -> E_fixed -> C` while strictly rejecting invalid single shifts (`B` alone, `C` alone, unknown fail-closed edges, overlap, or weekly-hour exceedance), skipping unrelated `(fixed, fixed)` historical pairs to avoid false infeasibility, and guaranteeing zero merged-sequence violations in both Greedy (conservatively skipping multi-shift lookahead gaps) and benchmark evaluation.
**Consequences:** Greedy remains intentionally conservative when bridging two existing shifts requires multi-shift lookahead without committing an intermediate step first (`B` rejected locally against `D` before `C` is picked); CP-SAT remains the recommended global batch solver.
**Status:** Accepted (Milestone 3.2.1)
**Date:** 2026-12-15

## ADR-019 — Milestone 4 LangGraph Shift-Recovery Orchestration, Bounded Agents, & PostgresSaver Checkpointing
**Context:** Milestone 4 requires turning shift cancellations into an observable, resumable multi-agent LangGraph workflow spanning Shift Monitor, Caregiver Matching, Compliance, and Scheduling Optimizer without allowing any agent to bypass deterministic hard compliance or auto-confirm `shift_assignments`.
**Options:**
1. Ad-hoc imperative service pipeline with in-memory JSON state blobs and no LangGraph checkpointer.
2. Add `langgraph` and `langgraph-checkpoint-postgres` (`PostgresSaver`), model durable application metadata in migration `0008` (`workflows`, `workflow_tasks`, `agent_executions`, `workflow_events`), isolate Alembic schema diffing from LangGraph's `checkpoints` tables via `env.py` `include_object`, keep `ShiftMonitorAgent` deterministic-first with optional `LLMGateway` enrichment + deterministic fallback, wrap Milestone 3 services behind `BoundedSchedulingToolset`, execute each graph node with per-step commits (avoiding snapshot rollbacks across `SchedulingService.generate_shift_recommendation` locks and preventing self-deadlock on `PostgresSaver.setup()` `CREATE INDEX CONCURRENTLY`), and wire `POST /shifts/{id}/cancel` (`trigger_recovery=True`) to idempotently run and return workflow + proposal traces.
**Decision:** Implement Option 2 cleanly on top of Milestone 3.2.1 without altering `0001`–`0007` or Neon.
**Rationale:** Provides durable PostgreSQL LangGraph checkpoints (`checkpoints` table + `checkpoint_count`) enabling crash recovery (`resume_from_checkpoint`), preserves full agency isolation and append-only audit trails across `WorkflowTask`/`AgentExecution`/`WorkflowEvent`, keeps `LLM_PROVIDER=fake` and zero paid billing dependencies in CI, and upholds proposal-only invariants until Milestone 6 human approval.
**Consequences:** `PostgresSaver.setup()` is guarded by a thread lock, skips automatic DDL on SSL/Neon endpoints, and runs only after closing open caller transactions; simulated offer delivery/response interpretation (Milestone 5) and human approval assignment confirmation (Milestone 6) remain deferred to their respective milestones.
**Status:** Accepted (Milestone 4)
**Date:** 2026-12-15

## ADR-020 — Milestone 4.1 Transactional Cancellation Outbox, Per-Node Idempotency, & Privacy Minimization
**Context:** Independent reliability review of Milestone 4 (`f79bae9`) identified four operational failure gaps and one privacy risk: (1) a crash between `CancellationService.cancel_shift()` commit and `WorkflowRun` creation left idempotent cancellation replays without a workflow, and `failed_retryable` workflows did not resume on replay; (2) LangGraph checkpoint persistence (`put_writes`/`put`) happens after node DB commits, creating a replay window that could re-invoke `LLMGateway` or `SchedulingService.generate_shift_recommendation()`; (3) failed attempts lacked explicit failed `WorkflowTask` error persistence and stranded `'running'` task cleanup; (4) concurrent recovery lacked non-blocking exclusive execution locks and an operator `POST /workflows/{workflow_id}/resume` endpoint; and (5) unrestricted cancellation `reason` free text could carry personal/health text into `ShiftMonitorAgent`'s optional LLM prompt.
**Options:**
1. Rely on best-effort application pre-checks without schema constraints or an outbox.
2. Introduce migration `0009`: transactional `workflow_outbox` recorded atomically inside `CancellationService.cancel_shift()`, composite `(id, agency_id)` FKs on `workflows` (`fk_workflows_trigger_event_agency`, `fk_workflows_recommendation_agency`) + `uq_workflows_trigger_event`, `scheduling_recommendations.source_workflow_id` (`uq_sched_rec_one_per_workflow`), and `workflow_tasks` durable per-node idempotency (`idempotency_key`, `result_json`, `error_code`, `error_summary`, `uq_workflow_tasks_one_completed_per_node`); wrap node execution in `_try_replay_completed_node` + `_reconcile_workflow_from_final_state` + `close_stale_running_tasks` + non-blocking process + PostgreSQL `pg_try_advisory_lock`; add `POST /api/v1/workflows/{workflow_id}/resume`; and normalize cancellation reasons via `categorize_cancellation_reason()` before any optional LLM prompt or graph snapshot.
**Decision:** Implement Option 2 cleanly on top of `f79bae9` without altering `0001`–`0008` or Neon.
**Rationale:** Converts cancellation-to-workflow dispatch and per-node application side effects into idempotent, replay-safe operations under real checkpoint failures (`put_writes` & `put`), prevents concurrent duplicate recovery execution, enforces end-to-end composite agency integrity in PostgreSQL, and eliminates raw PII/medical free text from external LLM prompts and traces.
**Consequences:** Cancellation replay tolerates concurrent execution safely by returning current state while explicit `/resume` rejects concurrent callers with `409`; automated periodic background outbox sweeping remains deferred to Milestone 7 workers.
**Status:** Accepted (Milestone 4.1)
**Date:** 2026-12-15

Add future ADRs; do not silently change these decisions.

## ADR-021: Simulator-Only Communication Agent, Fail-Closed Classification, and Human-Gated Approval (Milestone 5)
- Date: 2026-12-15
- Context: Milestone 5 adds simulated caregiver offer drafting and reply classification while preserving deterministic compliance, safe prompt-injection defense, and zero unapproved schedule mutations.
- Decision:
  - Enforce `channel IN ('simulator')` at both service (`SIMULATOR_MODE=true`) and PostgreSQL check-constraint levels in migration `0010` (`offers` & `caregiver_responses`), blocking real external SMS/email/voice dispatch unless explicitly authorized in a future milestone.
  - Bound `CommunicationAgent` to eligible ranked candidates from the workflow's persisted `SchedulingRecommendation` (`selected` + `alternatives`, never unverified/ineligible caregivers), enforcing monotonic attempt limits (`max_offer_attempts` default `3`), `uq_offers_one_pending_per_workflow`, and `uq_offers_one_accepted_per_workflow`.
  - Wrap untrusted simulated caregiver text in strict `[UNTRUSTED_CAREGIVER_REPLY_START]`/`[UNTRUSTED_CAREGIVER_REPLY_END]` delimiters, scrub sensitive details (`sanitize_simulator_text`) prior to LLM prompt construction / DB storage / traces, fail closed as `UNCLEAR` when prompt-injection patterns appear, block LLM `ACCEPT` unless deterministic classification is already `ACCEPT` (Milestone 5.1 hardening covering `UNCLEAR` as well as `CONDITIONAL`, `QUESTION`, and `REJECT` regardless of confidence), hold `CONDITIONAL`/`QUESTION`/`UNCLEAR` workflows in `clarification_pending` until explicit `POST /offers/{id}/resolve-clarification` (`0011`), allow at most one malformed-JSON repair retry, and keep `ACCEPT` strictly in `workflow.status='approval_pending'` without mutating `shift_assignments` (Milestone 6).
- Consequences: Prompt injections and partial availability replies cannot leak into confirmed assignments; concurrent response races and expired windows deterministically return `409 Conflict` under atomic `expected_version` updates.
