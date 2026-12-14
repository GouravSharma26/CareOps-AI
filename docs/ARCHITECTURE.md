# System Architecture

## 1. Architecture style

Use a modular monolith initially, with clear internal boundaries. Do not prematurely split into microservices. The API, workflow worker, scheduler, and frontend may run as separate processes/containers while sharing a well-defined codebase and database.

## 2. Logical layers

1. **Presentation:** React dashboard and API client.
2. **API/application:** FastAPI routes, authentication, request validation, use cases.
3. **Orchestration:** LangGraph supervisor, graph nodes, state, checkpoints, interrupt/resume.
4. **Agent domain:** Narrow agents and typed task contracts.
5. **Domain services:** eligibility, scheduling, offers, approvals, assignment.
6. **Infrastructure:** PostgreSQL, Redis, LLM provider, simulator, observability.
7. **Evaluation:** scenario generator, baselines, metrics, experiment runner.

## 3. Key architectural rule

LLMs propose and interpret; deterministic services decide whether an operation is permitted and commit authoritative state.

The LLM must never:
- issue raw SQL,
- directly update assignment tables,
- bypass eligibility,
- change approval status,
- invoke arbitrary URLs or shell commands,
- alter its own tool permissions.

## 4. Runtime components

### API process
- Authenticates users.
- Validates requests.
- Creates domain events.
- Starts or queries workflows.
- Handles approvals and safe command endpoints.

### Workflow worker
- Runs LangGraph workflows.
- Uses persistent checkpointer.
- Executes bounded agent tools.
- Emits traces and workflow events.
- Pauses at human approval interrupts.

### Background worker
- Handles delayed simulator replies, timeout jobs, retries, scheduled checks, and evaluation runs.
- Must use idempotent jobs.

### PostgreSQL
- Authoritative operational records.
- Workflow metadata and audit.
- LangGraph checkpoint tables if supported by selected checkpointer.
- pgvector only for retrieval use cases.

### Redis
- Queue/broker and short-lived cache.
- Never the only durable store for important workflow or assignment state.

### LLM gateway
- Provider abstraction.
- Timeouts, retries, rate limits, usage tracking, structured outputs.
- No secrets in prompt text or logs.

## 5. Workflow execution pattern

Use LangGraph for stateful orchestration. Each node calls an application service or typed agent. Avoid embedding database business logic directly inside prompts.

Suggested graph nodes:
- `ingest_event`
- `inspect_shift`
- `retrieve_candidates`
- `validate_candidates`
- `optimize_candidates`
- `draft_offer`
- `dispatch_simulated_offer`
- `wait_for_response`
- `interpret_response`
- `request_approval`
- `commit_assignment`
- `recover_or_escalate`
- `write_audit_summary`
- `complete`

Use conditional edges for:
- no recovery needed,
- no eligible candidates,
- invalid/expired response,
- rejection/timeout,
- approval/rejection,
- transient/system error,
- unresolved state requiring human action.

## 6. Persistence and resumability

- Use a supported persistent LangGraph checkpointer backed by PostgreSQL.
- Store a stable workflow/thread ID.
- Store business workflow status independently of graph internals.
- Persist external events before starting graph execution.
- Use an outbox or equivalent reliable dispatch mechanism so event persistence and job scheduling cannot silently diverge.
- On restart, resume from checkpoint; do not replay irreversible side effects blindly.
- Before every side effect, check idempotency key and current business state.

## 7. Concurrency and consistency

- Use database transactions for assignment confirmation.
- Lock the target shift row or use an appropriate optimistic concurrency/version check.
- Enforce no overlapping active assignments at the database/domain level where feasible.
- Validate caregiver availability again at commit time.
- Approval references a proposal version; if shift/candidate facts changed, mark approval stale and require re-review.
- Use unique constraints for event IDs, idempotency keys, and active assignment invariants.
- Handle race conditions where two caregivers accept or two coordinators approve.

## 8. Tool boundary

Each agent receives only the tools it needs. Tools are Python functions with typed input/output schemas, authorization checks, timeout limits, and audit metadata.

Tool categories:
- Read tools: get shift, list candidates, retrieve credentials, query availability.
- Compute tools: calculate travel estimate, run optimizer, validate rules.
- Draft tools: create offer draft, create approval proposal.
- Side-effect tools: dispatch simulator message, commit assignment. These require explicit policy gates and cannot be directly exposed to an LLM without backend validation.

## 9. Failure handling

Classify failures:
- transient infrastructure error,
- rate limit,
- model timeout,
- invalid model output,
- business rule rejection,
- no eligible candidate,
- expired offer,
- stale approval,
- concurrency conflict,
- permission denial.

Only transient errors are automatically retried. Business failures must route through workflow logic. Permission errors must not be retried automatically.

## 10. Scalability path

Start with one API process, one workflow worker, one background worker, PostgreSQL, Redis. Add horizontal workers and queue partitioning only after measuring load. Preserve tenant scoping and idempotency when scaling.
