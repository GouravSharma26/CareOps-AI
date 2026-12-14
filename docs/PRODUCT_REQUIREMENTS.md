# Product Requirements Document (PRD)

## 1. Product summary

CareOps AI is a multi-agent operations coordination prototype for a fictional US home-care agency. Its first and primary workflow is recovery of an uncovered caregiver shift after cancellation.

The product demonstrates how specialized agents, deterministic business rules, optimization, human approval, and durable workflow execution can work together.

## 2. Users and roles

### Agency coordinator
- Views shifts, uncovered shifts, candidate recommendations, workflow traces, and pending approvals.
- Reviews evidence and approves/rejects proposed assignments.
- Handles escalations.

### Agency administrator
- Manages synthetic agency configuration, roles, policy settings, and demo data.
- Views audit and operational metrics.

### Researcher/developer
- Runs simulations and evaluation experiments.
- Compares baseline and adaptive orchestration strategies.
- Inspects traces, model usage, failure recovery, and results.

## 3. Primary user journey

1. Coordinator opens the operations dashboard.
2. A synthetic caregiver cancellation is created.
3. The system records a shift event and starts a recovery workflow.
4. Shift Monitor confirms the shift is uncovered.
5. Matching retrieves candidate caregivers.
6. Compliance validates each candidate deterministically.
7. Optimizer ranks feasible candidates using configured objective weights.
8. Communication drafts an offer; simulator records delivery and response.
9. A candidate's acceptance is checked against offer validity and current availability.
10. The system creates an approval request.
11. Coordinator inspects recommendation evidence and approves/rejects.
12. On approval, backend performs an atomic assignment transaction.
13. Audit Agent creates a concise evidence-based summary.
14. Dashboard shows final status and metrics.

## 4. MVP scope

- Synthetic agencies, clients, caregivers, credentials, skills, availability, shifts.
- Cancellation event creation.
- Stateful shift-recovery workflow.
- Shift Monitor, Matching, Compliance, Optimization, Communication, Recovery, Audit agents.
- Human approval gate before assignment.
- Simulated caregiver communication only.
- Durable workflow state/checkpointing.
- Audit trail and execution trace.
- React operations dashboard.
- Evaluation harness with deterministic scenarios.
- Docker Compose local setup and documented deployment.

## 5. Later scope

- Documentation Agent using synthetic care notes and retrieval.
- Voice receptionist prototype using recorded/synthetic test utterances only.
- Dynamic agent selection research.
- Multi-agency tenant administration.
- External SMS integration after explicit human approval.
- Advanced policy configuration and scenario authoring.

## 6. Explicit non-goals

- Reproducing MapleCare's proprietary product or source code.
- Real patient or caregiver data in the default project.
- Real scheduling, hiring, payroll, billing, or external messaging.
- Clinical diagnosis, treatment, triage, or medical recommendations.
- Autonomous decisions with legal, clinical, employment, or safety consequences.
- Claiming HIPAA compliance or clinical validation.
- Training a foundation model from scratch.
- Using an LLM as the source of truth for availability, credentials, eligibility, or assignment transactions.

## 7. Product principles

1. Human accountability for consequential actions.
2. Evidence-backed recommendations.
3. Deterministic constraints for safety-critical eligibility.
4. Explicit uncertainty and missing-data handling.
5. Least privilege for tools and data.
6. Reproducible experiments.
7. Observability by design.
8. Graceful degradation when an LLM or dependency is unavailable.

## 8. Functional requirements

### FR-01 Shift management
Create, view, cancel, and update synthetic shifts. Validate time ranges and agency ownership.

### FR-02 Event ingestion
Record events with event IDs, timestamps, source, schema version, and idempotency key. Duplicate event delivery must not create duplicate workflows.

### FR-03 Candidate retrieval
Retrieve caregivers using deterministic filters: agency, active status, availability, skill requirements, credentials, geographic/service region, and working-hour limits.

### FR-04 Compliance validation
Return pass/fail/unknown for each rule with evidence. Unknown must not be treated as pass.

### FR-05 Optimization
Rank only eligible candidates. Hard constraints cannot be traded off against soft objective weights.

### FR-06 Communication simulation
Generate offers and simulate accept/reject/conditional/timeout responses. Offers expire and cannot be accepted after expiry.

### FR-07 Approval
Require authenticated coordinator approval for assignment confirmation. Approval must bind to a specific proposal version and expire or become stale if underlying facts change.

### FR-08 Assignment
Use a transaction and concurrency controls to prevent overlapping assignments and double booking.

### FR-09 Recovery
Retry only transient errors with bounded exponential backoff and jitter. Business-level failures route to alternative candidates or human escalation.

### FR-10 Audit
Record who/what performed each action, relevant input/output references, timestamp, correlation ID, and approval linkage. Do not log secrets or unnecessary sensitive data.

### FR-11 Evaluation
Run versioned scenarios against baseline and proposed orchestration strategies and export reproducible results.

## 9. Non-functional requirements

- Typed API contracts and schema validation.
- Structured logs with correlation and workflow IDs.
- Explicit timeout and retry budgets.
- Idempotent event processing and write actions.
- Database transaction safety.
- Role-based access control.
- Tenant scoping in all relevant queries.
- Configurable model provider and model name.
- No hard-coded credentials.
- Automated test suite.
- Accessible and responsive dashboard.
- Clear setup instructions.

## 10. MVP acceptance criteria

The MVP is accepted when:
- A user can seed synthetic data.
- A cancellation starts exactly one workflow.
- Candidates are filtered by deterministic eligibility rules.
- Ineligible candidates never reach the assignment proposal.
- Optimization produces a reproducible ranked list for the same input/configuration.
- Simulated caregiver responses are processed correctly.
- The workflow pauses for coordinator approval.
- Approval leads to exactly one valid assignment.
- Rejection routes to the next candidate or escalation.
- Duplicate events/actions do not duplicate assignments.
- A workflow can resume after a process restart from persisted state.
- The dashboard exposes status, trace, evidence, approvals, and audit history.
- Tests cover duplicate, timeout, conflict, stale approval, and dependency failure scenarios.
