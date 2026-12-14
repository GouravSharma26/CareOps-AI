# Implementation Roadmap

Build in vertical slices. The timeline is indicative; quality gates determine progress.

## Milestone 0 — Repository reconnaissance and design
- Inspect repository and current environment.
- Confirm Python/Node versions and package tooling.
- Create project skeleton.
- Add lint/format/test setup.
- Add Docker Compose for local dependencies.
- Create architecture decision records.
Acceptance: clean local startup and CI skeleton.

## Milestone 1 — Domain and synthetic data
- Define Pydantic/domain models.
- Create Alembic migrations.
- Seed synthetic agency, clients, caregivers, skills, credentials, availability, shifts.
- Add data quality validation.
Acceptance: repeatable seed and domain unit tests.

## Milestone 2 — Core API
- CRUD for shifts, caregivers, availability.
- Cancellation event endpoint.
- Auth and agency scoping.
- Idempotency.
Acceptance: API integration tests and OpenAPI contract.

## Milestone 3 — Deterministic recovery services
- Candidate retrieval.
- Compliance engine.
- OR-Tools optimization.
- Proposal schema and evidence.
Acceptance: reproducible candidate and solver tests.

## Milestone 4 — First LangGraph workflow
- Shift Monitor.
- Matching.
- Compliance.
- Optimizer.
- Persistent checkpoint.
Acceptance: cancellation produces proposal and trace.

## Milestone 5 — Communication simulator
- Offer drafting.
- Simulated delivery and responses.
- Acceptance/rejection/conditional/timeout handling.
Acceptance: response scenarios pass.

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
