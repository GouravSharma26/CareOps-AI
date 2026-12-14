# Observability, Operations, and Incident Handling

## 1. Structured logging

Every log should include where applicable:
- timestamp,
- severity,
- service,
- environment,
- request ID,
- correlation ID,
- workflow ID,
- task ID,
- agent ID,
- event name,
- duration,
- safe error code.

Do not log secrets, full auth headers, or unnecessary sensitive content.

## 2. Tracing

Trace:
- incoming event,
- API request,
- workflow graph execution,
- each agent invocation,
- each tool call,
- LLM request,
- database transaction,
- approval pause/resume.

Use OpenTelemetry-compatible spans. Include model/prompt versions as safe attributes.

## 3. Metrics

Operational:
- active workflows,
- workflow completion/failure,
- queue depth,
- processing latency,
- retries,
- escalation count.

AI:
- model latency,
- token usage,
- cost estimate,
- invalid structured output,
- tool-call failure,
- agent task success.

Safety:
- invalid candidate rejected,
- stale approval blocked,
- duplicate action prevented,
- assignment conflict,
- policy unknown count.

## 4. Alerts for demo deployment

- Workflow stuck beyond configured SLA.
- Retry budget exhausted.
- Database unavailable.
- Queue backlog over threshold.
- Elevated LLM error rate.
- Any attempted forbidden side effect.
- Assignment invariant violation.

## 5. Incident runbook

1. Identify affected workflow IDs.
2. Inspect trace and last durable checkpoint.
3. Determine if side effect committed.
4. Check idempotency and database state.
5. Do not blindly replay workflow.
6. If assignment state is uncertain, pause and request human review.
7. Record incident and corrective action.
8. Add a regression test.

## 6. Graceful degradation

- LLM unavailable: use deterministic workflow where possible; otherwise pause/escalate.
- Redis unavailable: do not lose persisted events; pause background processing.
- Database unavailable: no writes; return dependency error.
- Vector search unavailable: disable retrieval-dependent feature; do not fabricate context.
- Monitoring unavailable: core safe operations may continue only if required audit persistence remains available.
