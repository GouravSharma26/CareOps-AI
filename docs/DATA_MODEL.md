# Data Model and Database Design

## 1. Design principles

- PostgreSQL is the system of record.
- UUID primary keys.
- UTC timestamps (`timestamptz`).
- Tenant/agency scoping on all operational records.
- Foreign keys and check constraints.
- Version columns for optimistic concurrency.
- Soft deletion only where justified; preserve audit history.
- JSONB for extensible structured evidence, not as a replacement for relational modeling.
- Store model/prompt/version metadata for reproducibility.
- Avoid storing unnecessary sensitive data.

## 2. Core entities

### agencies
`id`, `name`, `timezone`, `status`, `settings_json`, `created_at`, `updated_at`.

### users
`id`, `agency_id`, `email`, `display_name`, `role`, `password_hash_or_external_subject`, `status`, timestamps.

### clients
`id`, `agency_id`, `display_name_or_synthetic_label`, `service_address_synthetic`, `care_requirements_json`, `status`, timestamps.

### caregivers
`id`, `agency_id`, `display_name`, `synthetic_phone`, `status`, `home_region`, `max_weekly_minutes`, `version`, timestamps.

### skills
`id`, `name`, `description`.

### caregiver_skills
`caregiver_id`, `skill_id`, `proficiency`, `verified_at`.

### credentials
`id`, `agency_id`, `caregiver_id`, `credential_type`, `status`, `issued_at`, `expires_at`, `verification_source`, `version`.

### caregiver_availability
`id`, `caregiver_id`, `start_at`, `end_at`, `availability_status`, `source`, `version`.

### shifts
`id`, `agency_id`, `client_id`, `start_at`, `end_at`, `timezone`, `status`, `required_staff_count`, `version`, timestamps.

### shift_requirements
`id`, `shift_id`, `skill_id`, `minimum_proficiency`, `is_mandatory`.

### shift_assignments
`id`, `agency_id`, `shift_id`, `caregiver_id`, `status`, `proposal_version`, `approved_by`, `approved_at`, `assigned_at`, `version`.

### shift_events
`id`, `agency_id`, `shift_id`, `event_type`, `source`, `event_payload`, `idempotency_key`, `occurred_at`, `received_at`.

### workflows
`id`, `agency_id`, `workflow_type`, `status`, `current_node`, `thread_id`, `correlation_id`, `started_at`, `completed_at`, `version`, `metadata`.

### workflow_tasks
`id`, `workflow_id`, `agent_id`, `status`, `input_ref`, `output_ref`, `attempt_count`, `started_at`, `completed_at`.

### agent_executions
`id`, `workflow_id`, `task_id`, `agent_name`, `agent_version`, `model_provider`, `model_name`, `prompt_version`, `input_hash`, `output_json`, `status`, `latency_ms`, `token_usage_json`, `error_code`, timestamps.

### offers
`id`, `workflow_id`, `shift_id`, `caregiver_id`, `status`, `message_draft`, `sent_at`, `expires_at`, `response_at`, `version`.

### caregiver_responses
`id`, `offer_id`, `raw_simulated_text`, `intent`, `structured_payload`, `confidence`, `received_at`.

### approval_requests
`id`, `workflow_id`, `proposal_version`, `proposed_action_json`, `evidence_refs`, `status`, `expires_at`, `created_at`.

### approval_decisions
`id`, `approval_request_id`, `reviewer_user_id`, `decision`, `note`, `decided_at`.

### audit_events
`id`, `agency_id`, `workflow_id`, `actor_type`, `actor_id`, `action`, `entity_type`, `entity_id`, `event_json`, `correlation_id`, `created_at`.

### evaluation_runs
`id`, `experiment_name`, `strategy_name`, `strategy_version`, `model_config_json`, `dataset_version`, `seed`, `status`, timestamps.

### evaluation_cases
`id`, `run_id`, `scenario_id`, `expected_json`, `actual_json`, `metrics_json`, `status`.

## 3. Important indexes and constraints

- Unique `shift_events.idempotency_key` within agency/source scope.
- Unique event source/event ID where available.
- Index shifts by agency/status/start time.
- Index caregiver availability by caregiver and time range.
- Index workflows by agency/status/created time.
- Index offers by workflow/status/expiry.
- Index approvals by agency/status/expiry.
- Index audit events by workflow/time.
- Foreign keys on all references.
- Check `end_at > start_at`.
- Check nonnegative work-hour limits.
- Prevent duplicate active assignments with a suitable partial unique index.
- Prevent overlapping caregiver assignments using a PostgreSQL exclusion constraint on a time range where feasible, or a transactionally locked domain validation if deployment constraints require it.

## 4. Assignment transaction

Within one database transaction:
1. Lock shift row and relevant caregiver scheduling scope.
2. Verify shift remains uncovered.
3. Verify approval is pending and proposal version matches.
4. Revalidate candidate availability, credentials, required skills, work-hour limits, and conflicts.
5. Verify offer was accepted and not expired.
6. Insert assignment.
7. Mark shift/offer/approval/workflow states consistently.
8. Insert audit event.
9. Commit.

On any failure, rollback and return a typed conflict/stale/validation result.

## 5. Migrations

Use Alembic (`backend/alembic.ini` and `backend/migrations/`). Every schema change must have a migration and downgrade strategy where safe. Destructive data migration requires human approval. Run migrations in CI against a clean database and verify schema sync (`alembic check`).

## 6. Milestone 1 Implemented ER Relationships & PostgreSQL Constraints

```mermaid
erDiagram
    agencies ||--o{ clients : owns
    agencies ||--o{ caregivers : owns
    agencies ||--o{ skills : owns
    agencies ||--o{ shifts : owns
    caregivers ||--o{ caregiver_skills : has
    skills ||--o{ caregiver_skills : assigned_to
    caregivers ||--o{ credentials : holds
    caregivers ||--o{ caregiver_availability : declares
    clients ||--o{ shifts : receives
    shifts ||--o{ shift_requirements : requires
    skills ||--o{ shift_requirements : required_for
    shifts ||--o{ shift_assignments : covered_by
    caregivers ||--o{ shift_assignments : assigned_to
    shifts ||--o{ shift_events : emits
    caregivers ||--o{ shift_events : referenced_in
    seed_runs ||--o{ seed_runs : provenance
```

### Implemented PostgreSQL Extensions & Invariants (`0001`, `0002`, & `0003`)
- **Required PostgreSQL extension:** `btree_gist` (`CREATE EXTENSION IF NOT EXISTS btree_gist;`), enabled in revision `0001`.
- **Agency-scoped composite foreign keys:** `clients`, `caregivers`, `skills`, and `shifts` expose `UNIQUE (id, agency_id)` so child records enforce `(entity_id, agency_id)` foreign keys, preventing cross-agency joins at the database level.
- **Immutable append-only `shift_events` history (hardened in `0002` & `0003`):** `shift_events` enforces `ON DELETE RESTRICT` on `shifts`, `caregivers`, and `agencies`, `Shift.events` uses `passive_deletes="all"` with no ORM delete cascade, `EventRepository` exposes only append (`record_event`) and read operations, and PostgreSQL `BEFORE UPDATE` / `BEFORE DELETE` triggers (`trg_shift_events_prevent_update`, `trg_shift_events_prevent_delete` calling `prevent_shift_event_mutation()`, added in `0003`) reject all `UPDATE` and `DELETE` statements on `shift_events`. Caregivers and shifts with historical events must use soft deactivation/archival (`status = 'inactive'` or `status IN ('cancelled', 'archived')`).
- **Interval & date checks:** `shifts.end_at > start_at`, `caregiver_availability.end_at > start_at`, `shift_assignments.assignment_end_at > assignment_start_at`, `credentials.expires_at > issued_at`, and `caregivers.max_weekly_minutes BETWEEN 0 AND 10080`.
- **Unique caregiver-skill pairs:** `UNIQUE (caregiver_id, skill_id)` on `caregiver_skills`.
- **Multi-caregiver shifts & overlap protection (hardened in `0002`):** `shift_assignments` allows distinct caregivers per shift (`uq_shift_assignments_active_pair` partial unique index on `(shift_id, caregiver_id)` where `status IN ('proposed', 'confirmed')`) while `excl_caregiver_confirmed_overlap` (`EXCLUDE USING gist (caregiver_id WITH =, tstzrange(assignment_start_at, assignment_end_at, '[)') WITH &&) WHERE (status IN ('confirmed', 'completed'))`) prevents overlapping confirmed or completed assignments for any caregiver while allowing cancelled/superseded records not to block new scheduling.
- **Duplicate cancellation prevention:** `uq_shift_events_agency_source_idempotency` plus partial unique indexes `uq_shift_events_caregiver_cancellation_with_cg` and `uq_shift_events_caregiver_cancellation_no_cg`.
- **Seed provenance (`seed_runs`, added in `0002`):** `UNIQUE (dataset_version, profile, seed)` tracks `generator_version`, `dataset_checksum`, `parameters_json`, `record_counts_json`, `status`, `created_at`, and `completed_at`.
- **Auth, sessions, & HTTP idempotency (`0004_add_users_sessions_and_idempotency`):**
  - `users`: agency-scoped operator accounts (`role IN ('admin', 'coordinator', 'researcher')`, Argon2id `password_hash`, `version`, `UNIQUE (id, agency_id)`).
  - `user_sessions`: server-side JWT tracking (`token_jti`, `expires_at > created_at`, `revoked_at`, `last_used_at`) enforcing immediate session revocation and account deactivation invalidation.
  - `idempotency_records`: stores `(agency_id, operation, idempotency_key)` + SHA-256 `request_hash` + `response_json` so concurrent/replayed cancellation requests return stored responses and conflicting payloads return `409 IDEMPOTENCY_CONFLICT`.
- **Scheduling intelligence policies & recommendations (`0005_add_scheduling_recommendations_and_cred_reqs`):**
  - `shift_credential_requirements`: per-shift explicit credential policies (`credential_type`, `is_mandatory`, composite `(shift_id, agency_id)` FK `ON DELETE CASCADE`, unique `(shift_id, credential_type)`). When none are attached, the deterministic compliance engine applies default agency baseline credentials (`CPR_FIRST_AID`, `BACKGROUND_CHECK`).
  - `scheduling_recommendations`: coordinator-reviewable explainable allocation proposals (`solver_mode IN ('ortools_cpsat', 'greedy_baseline')`, `status IN ('proposed', 'partial', 'uncovered', 'infeasible', 'superseded', 'reviewed')`, `shift_version_snapshot`, `objective_value`, `objective_breakdown_json`, `compliance_summary_json`, `recommendations_json`, `infeasibility_reason`, `explanation_summary`, `runtime_ms`) with composite `(shift_id, agency_id)` FK `ON DELETE RESTRICT` so historical scheduling proposals are preserved alongside `shift_events` and never auto-write `shift_assignments`.
- **Scheduling recommendation concurrency & termination hardening (`0006_harden_scheduling_recommendations`, Milestone 3.1):**
  - Adds `solver_termination_status IN ('OPTIMAL', 'FEASIBLE', 'INFEASIBLE', 'UNKNOWN', 'MODEL_INVALID')`, `coverage_outcome IN ('full', 'partial', 'uncovered')`, and SHA-256 `credential_policy_hash` (`String(64)`).
  - Enforces a PostgreSQL partial unique index `uq_sched_rec_one_active_per_shift` ON `(shift_id)` WHERE `status IN ('proposed', 'partial', 'uncovered', 'infeasible')`, guaranteeing at most one active proposal per shift at the database layer alongside `FOR UPDATE` serialization and shift-version/credential-policy freshness re-checks.
- **Full scheduling-policy fingerprint (`0007_add_scheduling_policy_fingerprint`, Milestone 3.2):**
  - Adds `scheduling_policy_fingerprint` (`String(64)`) to `scheduling_recommendations` covering `agency.timezone`, `agency.settings_json` (`region_distances`, `max_travel_km`, `min_transfer_buffer_minutes`, `fail_closed_unknown_travel`, `soft_overtime_threshold_minutes`, etc.), credential requirements, and skill requirements. Updating agency scheduling settings supersedes active agency proposals inside the same transaction. Future assignment approval (Milestone 6) must still revalidate live caregiver status, credentials, skills, availability, and schedule inside the approval transaction rather than trusting cached proposals.
- **LangGraph workflow runs, node tasks, agent traces, & transitions (`0008_add_workflow_runs_and_agent_traces`, Milestone 4):**
  - `workflows`: agency-scoped durable workflow state (`workflow_type IN ('shift_recovery')`, `status`, `current_node`, unique `thread_id`, partial unique `(agency_id, workflow_type, idempotency_key)`, composite `(shift_id, agency_id)` FK `ON DELETE RESTRICT`, optional `trigger_event_id` FK `shift_events.id`, optional `recommendation_id` FK `scheduling_recommendations.id`, `state_snapshot_json`, `version`).
  - `workflow_tasks`: per-node execution attempts (`status IN ('running', 'completed', 'failed', 'skipped')`) with composite `(workflow_id, agency_id)` FK `ON DELETE RESTRICT` and `UNIQUE (id, agency_id)`.
  - `agent_executions`: bounded agent audit records (`agent_name`, `agent_version`, `model_provider`, `model_name`, `prompt_version`, SHA-256 `input_hash`, typed `output_json`, `latency_ms`, `token_usage_json`, `error_code`) referencing `(workflow_id, agency_id)` and `(task_id, agency_id)`.
  - `workflow_events`: append-only chronological transition log (`UNIQUE (workflow_id, sequence_no)`, `sequence_no >= 1`) recording workflow transitions (`workflow_started`, `node_completed`, `workflow_failed`).
  - LangGraph `PostgresSaver` checkpoint tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) store serialized graph superstep checkpoints keyed by `thread_id` and are excluded from Alembic schema diffing via `env.py`'s `include_object`.
- **Workflow reliability outbox, per-node idempotency, & composite tenant FKs (`0009_harden_workflow_reliability_and_tenant_fks`, Milestone 4.1):**
  - Adds composite parent uniqueness `UNIQUE (id, agency_id)` on `shift_events` and `scheduling_recommendations`, replaces `workflows`' single-column `trigger_event_id`/`recommendation_id` foreign keys with agency-consistent composite foreign keys (`fk_workflows_trigger_event_agency`, `fk_workflows_recommendation_agency`, `ON DELETE RESTRICT`), and enforces 1-to-1 trigger-event uniqueness (`uq_workflows_trigger_event` ON `(agency_id, workflow_type, trigger_event_id)` WHERE `trigger_event_id IS NOT NULL`).
  - Adds `scheduling_recommendations.source_workflow_id` with composite FK `(source_workflow_id, agency_id) -> workflows(id, agency_id)` and partial unique index `uq_sched_rec_one_per_workflow`, eliminating duplicate/superseded proposals across checkpoint crash windows.
  - Adds `workflow_tasks` columns (`idempotency_key`, `result_json`, `error_code`, `error_summary`) and partial unique index `uq_workflow_tasks_one_completed_per_node`, guaranteeing at-most-once committed application effects under at-least-once LangGraph node execution.
  - Introduces `workflow_outbox` (`WorkflowOutbox`) committed atomically alongside `ShiftEvent` + `IdempotencyRecord` in `CancellationService.cancel_shift(trigger_recovery=True)`, ensuring crash/replay recovery creates or resumes workflows deterministically with `uq_workflow_outbox_trigger_event`.

- **Milestone 5 Simulated Offers & Caregiver Responses (migration `0010_add_offers_and_caregiver_responses`)**:
  - Extends `workflows.status` check constraint with Milestone 5 communication lifecycle states (`offer_drafted`, `offer_pending`, `response_received`, `approval_pending`, `all_offers_exhausted`).
  - Adds `offers` (`Offer`, `backend/app/models/offer.py`): agency-scoped simulator-only offers with composite foreign keys `(workflow_id, agency_id) -> workflows`, `(shift_id, agency_id) -> shifts`, `(caregiver_id, agency_id) -> caregivers`, `(recommendation_id, agency_id) -> scheduling_recommendations`, `channel IN ('simulator')` check constraint preventing non-simulator persistence, `expires_at > sent_at` check, `uq_offers_workflow_attempt` (`(workflow_id, attempt_number)`), optimistic concurrency `version`, and partial unique indexes `uq_offers_one_pending_per_workflow` and `uq_offers_one_accepted_per_workflow`.
  - Adds `caregiver_responses` (`CaregiverResponse`, `backend/app/models/offer.py`): agency-scoped classified simulated caregiver replies with composite FKs to `offers` & `caregivers`, `uq_caregiver_responses_offer_id` (enforcing single authoritative reply per offer), `intent IN ('ACCEPT', 'REJECT', 'CONDITIONAL', 'QUESTION', 'UNCLEAR')`, `confidence` bounded `[0.0, 1.0]`, and `model_provider`, `model_name`, `prompt_version` provenance; persists only privacy-scrubbed text (`sanitize_simulator_text`).

- **Milestone 5.1 Clarification-Pending Workflow State (migration `0011_add_clarification_pending_workflow_status`)**:
  - Preserves `0001`–`0010` untouched and extends `workflows.status` check constraint with `clarification_pending` so `CONDITIONAL`, `QUESTION`, and `UNCLEAR` replies hold the workflow cleanly until explicit coordinator resolution (`/offers/{id}/resolve-clarification`).
