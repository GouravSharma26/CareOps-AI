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

## 4. Test doubles

Use deterministic fake LLM provider for most tests. Use live LLM integration tests only as opt-in tests requiring configured credentials and human-approved cost. Never make CI depend on a paid provider.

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
