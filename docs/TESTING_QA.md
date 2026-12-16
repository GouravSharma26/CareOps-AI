# Testing and Quality Assurance

## 1. Testing pyramid

- Unit tests: domain rules, schemas, scoring, state transitions.
- Integration tests: PostgreSQL, Redis, LangGraph persistence, API services.
- Contract tests: API and agent input/output schemas.
- Workflow tests: complete graph paths.
- End-to-end tests: browser journey from cancellation to approval.
- Evaluation tests: scenario benchmark and metrics.
- Security tests: tenant isolation, prompt injection, permissions, rate limits.

## 2. Critical test cases

### Shift and candidate
- cancellation of assigned shift,
- cancellation of unassigned shift,
- invalid shift ID,
- wrong agency,
- duplicate event,
- no candidates,
- expired credential,
- missing credential,
- unavailable caregiver,
- overlapping shift,
- work-hour limit exceeded.

### Communication
- acceptance,
- rejection,
- conditional acceptance,
- unclear reply,
- late reply,
- duplicate reply,
- response after offer expiry,
- malformed message,
- prompt injection in message.

### Approval
- approval by authorized coordinator,
- approval by unauthorized role,
- rejection,
- stale proposal,
- expired approval,
- concurrent approvals,
- assignment conflict after approval.

### Reliability
- LLM timeout,
- invalid structured output,
- Redis outage,
- database outage,
- worker restart during pause,
- duplicate resume event,
- retry budget exhausted,
- recovery agent failure.

## 3. Quality gates

- Formatting and linting pass.
- Type checking passes.
- Unit and integration tests pass.
- Migration tests pass.
- No critical dependency vulnerability known.
- API OpenAPI schema generated.
- Frontend build passes.
- End-to-end primary journey passes.
- Synthetic-data-only check passes.
- No secrets committed.
- Docs updated.

## 4. Test doubles & PostgreSQL integration setup

Use deterministic fake LLM provider (`LLM_PROVIDER=fake`) for all unit tests and CI. Use live LLM or Neon integration tests only as opt-in tests (`CAREOPS_RUN_LIVE_TESTS=1`) requiring configured credentials and human-approved cost. Never make CI depend on a paid provider.

PostgreSQL model, constraint, and migration tests (`backend/tests/test_postgres_models_and_migrations.py`, marked `@pytest.mark.postgres`):
- Run against a dedicated local/CI PostgreSQL test database (`careops_ai_test`) created empty, migrated through `0001 -> 0002 -> 0003 -> 0002 -> head` and `downgrade base -> head`, and explicitly guarded to refuse running against Neon/SSL or non-local hosts.
- Verify `ON DELETE RESTRICT` immutable `ShiftEvent` protection (caregiver/shift hard delete rejected; soft `inactive`/`archived` allowed), `0003` append-only triggers (direct SQL and ORM `UPDATE`/`DELETE` on `shift_events` rejected at database level), `status IN ('confirmed', 'completed')` overlap exclusion (including `cancelled`/`superseded` non-blocking & adjacent intervals), and concurrent 4-thread `SeedService` + conflict detection tests.
- Run offline unit tests only: `pytest backend/tests -m "not postgres" -v`.
- Run PostgreSQL integration tests: `pytest backend/tests -m postgres -v`.

Milestone 2 & 2.1 auth, RBAC, API, and concurrency coverage (`backend/tests/test_auth_unit.py`, `backend/tests/test_postgres_api_integration.py`, `frontend/tests/App.test.tsx`):
- Unit tests verify Argon2id hashing, JWT `iss`/`aud`/expiry/tamper rejection, session-bound CSRF token verification, production cookie/HTTPS CORS config enforcement, dummy Argon2id verification on missing-user login paths, bounded LRU/expired-key sliding-window cleanup (`AUTH_RATE_LIMIT_MAX_KEYS`), independent IP/account rate limits, `TRUSTED_PROXY_IPS` multi-hop IPv4/IPv6 CIDR validation & spoofing rejection, `bootstrap_admin` env validation, and OpenAPI v1 route coverage.
- PostgreSQL integration tests verify against a dedicated local `careops_ai_api_test` DB (refusing Neon/SSL): `bootstrap-admin` CLI idempotency, JWT suppression on browser logins, `Cache-Control: no-store` on auth/user responses, Bearer and `HttpOnly` cookie + `Origin`/`Referer` + CSRF flows, logout session revocation & cookie/CSRF replay rejection, generic login errors, `X-Forwarded-For` spoofing resistance, role permissions, cross-agency `404` isolation, SQL `limit`/`offset` user pagination, barrier-synchronized 2-thread concurrent PostgreSQL races across caregiver, availability, shift update, shift archival (plus archived shift assignment rejection), user deactivation (plus atomic same-transaction session revocation rollback), and shift cancellation/idempotent replay, plus DB rollback checks.
- Frontend Vitest suite (`frontend/tests/App.test.tsx`) verifies cookie-based `login -> authenticated state -> full page reload -> /auth/me session & CSRF recovery -> CSRF-protected shift urgency mutation -> logout -> rejected replay` with zero `sessionStorage`/`localStorage` usage.

Milestone 3 Scheduling Intelligence coverage (`backend/tests/test_scheduling_intelligence_unit.py`, `backend/tests/test_postgres_scheduling_integration.py`):
- Unit tests verify all 9 `DeterministicComplianceEngine` hard rules (`CAREGIVER_ACTIVE`, `NO_DUPLICATE_ACTIVE_ASSIGNMENT`, `REQUIRED_SKILLS`, `REQUIRED_CREDENTIALS`, `AVAILABILITY_COVERAGE`, `NO_SCHEDULE_OVERLAP`, `WEEKLY_HOUR_LIMIT`, `REGIONAL_REACHABILITY`, `SEQUENTIAL_TRAVEL_FEASIBILITY`), agency-local Monday 00:00 interval splitting (`split_interval_by_agency_weeks`) incl. multi-week shifts and DST spring-forward (`120` min)/fall-back (`240` min), directional sequential transfer checks (`North->South` vs `South->North`), explicit separation of OR-Tools termination statuses (`OPTIMAL`, `FEASIBLE`, `INFEASIBLE`, `UNKNOWN`, `MODEL_INVALID`) vs coverage outcomes (`full`/`partial`/`uncovered`), `retrieval_recall = None` on empty eligible sets, and the deterministic 50-seed 8-scenario evaluation suite (`run_multi_seed_evaluation_suite`).
- PostgreSQL integration tests verify against a dedicated local `careops_ai_sched_test` DB (refusing Neon/SSL): migrations `0004 <-> 0005 <-> 0006 <-> 0007`, SQL coarse candidate retrieval before relationship eager loading, separate cross-week `ROW_NUMBER()` nearest prior/next sequential-travel retrieval (`Sunday 23:50 -> Monday 00:30` and `Monday -> next Monday` while isolating Week 2 hours to `0`), per-shift historical continuity (`assignment_end_at <= target_shift.start_at`), `recall is None` on empty ground truth, `uq_sched_rec_one_active_per_shift` partial unique index enforcement, barrier-synchronized concurrent single-shift and batch recommendation persistence, automatic proposal superseding on credential/skill/agency-policy change (`PATCH /agencies/me`), mid-flight shift-version, credential-policy, and full `scheduling_policy_fingerprint` `409` staleness rejection, atomic multi-shift batch rollback on error, and `shift_assignments` count invariance.
- Unit tests additionally verify Milestone 3.2 consecutive selected-shift arc chains (`A->B->C` allowed with unmapped/infeasible `A->C`, reversed-direction rejections), `multi-stop-travel-stress-v1`, lexicographic Pass 1 (weighted coverage) + Pass 2 (soft costs under `10_000_000` soft weights), and Pass 2 `UNKNOWN` timeout fallback retaining Pass 1 coverage as `FEASIBLE`.
- Milestone 3.2.1 regression tests verify combined existing + proposed chronological chain travel both offline (`test_m321_bridged_existing_plus_proposed_sequential_chain`, `test_m321_fixed_assignment_between_two_proposed_shifts`) and against PostgreSQL (`test_10_batch_existing_plus_proposed_sequential_chain_and_single_shift_preservation`): `A_fixed -> B -> C -> D_fixed` joint bridging selects `B` and `C` with `0` merged violations while `B` alone, `C` alone, reversed direction, missing `B->C` fail-closed route, overlap, weekly-hour cap overflow, and single-shift `inspect_shift_candidates` remain rejected; `evaluate_plan_metrics` catches corrupted partial merged plans; and intermediate fixed assignments (`B -> E_fixed -> C`) allow both proposed shifts under both CP-SAT and Greedy.

Milestone 4 & 4.1 LangGraph Workflow & Bounded Agent coverage (`backend/tests/test_workflows_unit.py`, `backend/tests/test_postgres_workflows_integration.py`):
- Unit tests verify registered bounded agent contracts (`shift_monitor`, `caregiver_matching`, `compliance`, `scheduling_optimizer`), libpq DSN SSL preservation (`to_libpq_dsn`), deterministic Shift Monitor classification with optional `LLMGateway` (`fake` provider) & graceful fallback when LLM calls fail, privacy minimization stripping names/phones/addresses/medical text from `LLMRequest.prompt` and traces via `categorize_cancellation_reason()`, and Milestone 4/4.1 OpenAPI routes incl. `POST /workflows/{workflow_id}/resume`.
- PostgreSQL integration tests verify against a dedicated local `careops_ai_wf_test` DB (refusing Neon/SSL): migrations `0007 <-> 0008 <-> 0009`, `alembic check` ignoring LangGraph tables cleanly, cancellation-triggered LangGraph workflow producing `proposal_ready` + persisted `SchedulingRecommendation` (`0` auto-confirmed `ShiftAssignment` rows) + real `PostgresSaver` checkpoint rows in `checkpoints`, idempotent replay when `WorkflowOutbox` is `'pending'` with no workflow yet, idempotent replay recovering interrupted/failed workflows & closing stranded `'running'` tasks cleanly, concurrent `/resume` serialization (`409` on second caller), real post-commit `PostgresSaver.put_writes` failure window on both `scheduling_optimizer` (reusing the single recommendation with 0 supersession/duplicate traces) and `shift_monitor` (`1` single `LLMGateway` call across crash + resume), cross-agency composite FK DB enforcement (`IntegrityError`), RBAC (`researcher` `403` on start/resume), and cross-agency `404` isolation.

## 5. Acceptance test: primary workflow

Given:
- a synthetic assigned shift,
- caregiver A cancels,
- caregiver B is eligible,
- caregiver C is ineligible due to expired credential,
- simulated caregiver B accepts,

When:
- coordinator approves the proposal,

Then:
- caregiver B is assigned,
- caregiver C is excluded,
- exactly one active assignment exists,
- audit records show evidence and approval,
- workflow status is completed,
- duplicate event/retry cannot create a second assignment.

### Milestone 5, 5.1, 5.1.1 & 5.1.2 Communication Simulator, Strict Guardrail & Privacy Coverage
- **Offline unit suite** (`backend/tests/test_communication_unit.py`): verifies bounded `CommunicationAgent` registry contract, simulator-only timezone-aware offer drafting, all 5 intents (`ACCEPT`, `REJECT`, `CONDITIONAL`, `QUESTION`, `UNCLEAR`), prompt-injection neutralization returning `UNCLEAR` (`injection_detected=True`), strict P1 non-acceptance guardrail forcing a `0.99` `ACCEPT` stub gateway against negated acceptances (`"I do not accept this shift."`, `"I don't accept this offer."`, `"I won't accept."`, `"I am not willing to take this shift."`, `"I cannot accept this."`), general/duration/partial/conditional replies (`"I accept if my childcare works out."`, `"Yes, I can cover the shift for two hours."`, `"Yes, I can cover the shift for 90 minutes."`, `"I can take it assuming traffic is light."`, `"I can take the shift, but only for the first four hours."`, `"Yes, I accept, but I can only work mornings."`, `"Yes, I can cover it from 8am to noon only."`, `"Yes, I can cover it from 8am to noon."`, `"I can take it if I can leave by 5pm."`), novel unseen qualifiers outside `_ACCEPT_ALLOWED_WORDS`, unclear phrases (`"Maybe, let me see."`, `"I will think about it."`, `"Could be possible."`, ambiguous hedges), `QUESTION`, and `REJECT` to stay non-ACCEPT with `guardrail_overridden=True`, clear unconditional `ACCEPT` preservation, provider failure & single malformed-JSON repair fail-safe behavior, PII/medication/condition scrubbing across both raw replies AND generated `conditions`/`questions`/`rationale` (prompts, outputs, & `AgentExecutionMetadata`), and OpenAPI registration including `/resolve-clarification`.
- **PostgreSQL integration suite** (`backend/tests/test_postgres_offers_integration.py`): verifies clean `0009 <-> 0011` migration roundtrip, PostgreSQL `channel IN ('simulator')` check constraint enforcement, cancellation -> LangGraph proposal -> simulator offer dispatch -> `ACCEPT` -> `workflow.status='approval_pending'` with `0` confirmed `ShiftAssignment` rows, forced-LLM-ACCEPT on deterministic `UNCLEAR` and on `"I accept if my childcare works out."` remaining in `clarification_pending` (never `approval_pending`), REST API verification that negated acceptances reject (`response_received`) and duration limits (`"Yes, I can cover the shift for two hours."`) enter `clarification_pending` (never `approval_pending`), explicit coordinator `/resolve-clarification` (`move_to_next_candidate`, `confirm_unconditional_accept`, `escalate`) unlocking `409 CLARIFICATION_REQUIRED`, PII/clinical redaction across raw replies AND LLM-generated `conditions`/`questions`/`rationale` withheld from `CaregiverResponse.structured_payload`, API responses, `agent_executions`, and `workflow_events`, `agent_executions` trace persistence for `communication`, multi-candidate `REJECT` & `expire` fallback loop (`auto_advance_next_candidate=true`) through `max_offer_attempts` to `all_offers_exhausted`, expired offer `409 OFFER_EXPIRED`, concurrent double `simulate-response` atomic race (`[200, 409]`), `simulator_mode=False` `403` guard, RBAC (`researcher` read-only `403`), and cross-agency `404` isolation.
