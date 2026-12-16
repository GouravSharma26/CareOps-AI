# Implementation Roadmap

Build in vertical slices. The timeline is indicative; quality gates determine progress.

## Milestone 0 — Repository reconnaissance and design (Completed)
- Inspect repository and current environment.
- Confirm Python/Node versions and package tooling.
- Create project skeleton.
- Add lint/format/test setup.
- Add Docker Compose for local dependencies.
- Create architecture decision records.
Acceptance: clean local startup and CI skeleton.

## Milestone 0.5 — Environment, LLM Gateway and Database Connectivity (Completed)
- Secure `SecretStr` settings and secret redaction.
- Provider-agnostic `LLMGateway` (`fake`, `gemini` via `google-genai`, `groq` via `groq`) with Gemini 3-retry policy, free-tier-gated Groq failover, and per-attempt metrics.
- SQLAlchemy 2 + psycopg 3 connectivity layer for local Docker PostgreSQL and TLS-enabled Neon.
Acceptance: mocked gateway/provider tests pass and live connectivity verified.

## Milestone 1 — Domain and synthetic data (Completed)
- Define Pydantic/domain models and SQLAlchemy 2 ORM entities (12 core tables incl. `seed_runs`).
- Create Alembic migrations (`0001_initial_domain_schema`, `0002_preserve_event_history_and_assignment_integrity`).
- Seed deterministic synthetic agencies, clients, caregivers, skills, credentials, availability, shifts, assignments, and cancellation events (`small` and `eval` profiles).
- Add data quality validation and PostgreSQL integration tests.
Acceptance: repeatable/concurrent seed, clean empty-DB migration, and domain/PostgreSQL tests pass.

## Milestone 1.1 — Append-only audit event protection (Completed)
- Add forward Alembic migration `0003_enforce_append_only_shift_events` with PostgreSQL `BEFORE UPDATE` and `BEFORE DELETE` triggers rejecting mutations on `shift_events`.
- Ensure `EventRepository` exposes only append and read operations while preserving caregiver/shift archival and `RESTRICT` foreign keys.
Acceptance: direct SQL and ORM `UPDATE`/`DELETE` on `shift_events` fail at the PostgreSQL trigger level; `0002 -> 0003 -> 0002 -> 0003` passes.

## Milestone 2 — Core operational APIs (Completed)
- Added `users`, `user_sessions`, and `idempotency_records` via Alembic `0004_add_users_sessions_and_idempotency`.
- Implemented Argon2id password hashing, HS256 JWT + DB-backed session revocation, login rate limiting (`429`), RBAC (`admin`, `coordinator`, `researcher`), and explicit `python -m app.cli.bootstrap_admin` CLI.
- Delivered agency-scoped REST modules (`/auth`, `/users`, `/agencies/me`, `/clients`, `/caregivers`, `/skills`, `/caregivers/{id}/credentials`, `/caregivers/{id}/availability`, `/availability/{id}`, `/shifts`, `/shifts/{id}/cancel`, `/shifts/{id}/archive`, `/shifts/{id}/events`, `/events/{id}`) with optimistic concurrency (`409`), `Idempotency-Key` concurrency/conflict safety, and a minimal React auth shell.
Acceptance: unit + PostgreSQL API integration tests, OpenAPI contract checks, and frontend Vitest/build checks pass.

## Milestone 3 — Deterministic recovery services (Completed)
- Candidate retrieval (`CandidateRetrievalEngine`) with agency isolation, skill/region pre-filtering, and measured 100% recall against exhaustive DB scans.
- Deterministic 8-rule compliance engine (`DeterministicComplianceEngine`) enforcing strict fail-closed `unknown` semantics for missing/unverified credentials, missing availability, and unmapped regions (`docs/SCHEDULING_INTELLIGENCE_SPEC.md`).
- Google OR-Tools CP-SAT single-shift and joint multi-shift optimizer (`CPSATScheduler`) + reproducible `GreedyScheduler` baseline.
- Additive migration `0005_add_scheduling_recommendations_and_cred_reqs`, explainable `SchedulingRecommendation` proposals (never auto-confirming assignments), and REST endpoints (`/shifts/{id}/candidates`, `/shifts/{id}/credential-requirements`, `/shifts/{id}/recommendations`, `/scheduling/optimize-batch`, `/scheduling/benchmark`).
Acceptance: unit compliance/solver tests, PostgreSQL `0005` integration tests, and paired Greedy vs OR-Tools benchmarks pass.

## Milestone 4 — First LangGraph workflow (Completed)
- Bounded toolset (`BoundedSchedulingToolset`) & registered agent contracts (`ShiftMonitorAgent`, `CaregiverMatchingAgent`, `ComplianceAgent`, `SchedulingOptimizationAgent`).
- Persistent LangGraph `StateGraph` (`shift_monitor -> [END | caregiver_matching -> compliance -> scheduling_optimizer] -> END`) backed by PostgreSQL `PostgresSaver` checkpointer (`checkpoints` tables).
- Migration `0008_add_workflow_runs_and_agent_traces` (`workflows`, `workflow_tasks`, `agent_executions`, `workflow_events`), `WorkflowService` idempotency + crash resumption, `POST /shifts/{id}/cancel` workflow integration (proposal-only, zero auto-assignments), and `/workflows/*` & `/agents/*` REST APIs.
Acceptance: cancellation produces proposal and trace (unit + PostgreSQL integration verified).

## Milestone 5 — Communication simulator (Completed)
- Forward migration `0010_add_offers_and_caregiver_responses` (`offers`, `caregiver_responses`, extended `workflows.status`), simulator-only check constraint (`channel IN ('simulator')`), and workflow partial unique indexes (`uq_offers_one_pending_per_workflow`, `uq_offers_one_accepted_per_workflow`).
- Bounded `CommunicationAgent` (`backend/app/agents/communication.py`) registered in `REGISTERED_AGENTS`, drafting privacy-safe timezone-aware offers and classifying untrusted replies (`ACCEPT | REJECT | CONDITIONAL | QUESTION | UNCLEAR`) with prompt-injection fail-closed handling, non-acceptance guardrails, and single malformed-JSON repair budget.
- `OfferService`, `OfferRepository`, and REST endpoints (`/workflows/{id}/offers`, `/offers/{id}`, `/offers/{id}/simulate-response`, `/offers/{id}/expire`) handling candidate fallback, expiry auto-advance, bounded `max_offer_attempts`, concurrent double-response `409` protection, and `approval_pending` handoff without auto-confirming `ShiftAssignment`.
Acceptance: all 5 reply intents, injection/conditional guardrails, expiry, fallback exhaustion, concurrent races, and cross-agency isolation tests pass on PostgreSQL.

## Milestone 6 — Human approval and assignment
- Approval UI/API.
- Stale proposal detection.
- Atomic assignment transaction.
- Audit event.
Acceptance: primary end-to-end journey passes; no duplicate assignment.

## Milestone 7 — Recovery and long-running execution
- Retry policies.
- Escalation.
- Worker restart/resume.
- Outbox or reliable job dispatch.
Acceptance: interruption and retry scenarios pass.

## Milestone 8 — Dashboard
- Command center.
- Shift calendar/list.
- Candidate evidence view.
- Workflow trace.
- Approval queue.
- Audit timeline.
Acceptance: coordinator can complete demo without API tooling.

## Milestone 9 — Evaluation framework
- Scenario generator.
- Ground-truth labels.
- Four baselines.
- Metrics and experiment records.
- Ablations.
Acceptance: reproducible experiment report.

## Milestone 10 — Adaptive orchestration
- Bounded planner.
- Dynamic agent selection.
- Model routing experiments.
- Safety fallback.
Acceptance: measured comparison against fixed strategy.

## Milestone 11 — Hardening and deployment
- Observability.
- Security checks.
- Docker build.
- CI/CD.
- Staging deployment after human approval.
Acceptance: documented smoke test and operational runbook.

## Milestone 12 — Optional Documentation Agent
Only after primary workflow is stable:
- synthetic notes,
- retrieval,
- structured extraction,
- evidence references,
- human review.
Acceptance: extraction and hallucination tests pass.

## Scope control

Do not begin voice, real SMS, payroll, recruitment, clinical features, or multiple LLM providers before the primary workflow and research harness are reliable.
