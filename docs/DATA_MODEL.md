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

Use Alembic. Every schema change must have a migration and downgrade strategy where safe. Destructive data migration requires human approval. Run migrations in CI against a clean database and an upgrade-from-previous-version database.
