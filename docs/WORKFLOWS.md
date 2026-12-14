# Workflow Specifications

## 1. Shift recovery — primary workflow

### Trigger
A validated `SHIFT_CANCELLED` event for an assigned shift.

### State machine
`RECEIVED -> INSPECTING -> MATCHING -> VALIDATING -> OPTIMIZING -> OFFER_DRAFTED -> OFFER_PENDING -> RESPONSE_RECEIVED -> APPROVAL_PENDING -> ASSIGNED -> COMPLETED`

Alternative states:
- `NO_CANDIDATES`
- `ESCALATED`
- `REJECTED`
- `EXPIRED`
- `FAILED_RETRYABLE`
- `FAILED_FINAL`
- `CANCELLED`
- `STALE_APPROVAL`

### Detailed flow

1. Persist incoming event with unique event ID/idempotency key.
2. Confirm agency, shift, current assignment, cancellation validity.
3. Mark shift as needing coverage through domain service.
4. Retrieve candidate pool using deterministic filters.
5. Fetch candidate facts in parallel where safe.
6. Run compliance validation; unknown or failed hard constraints exclude candidate.
7. Run optimizer on eligible candidates only.
8. Select top candidate and prepare offer draft.
9. Simulator dispatches offer and creates an offer expiry.
10. Await response using durable workflow pause/event resume.
11. Parse response into typed intent.
12. If rejection/timeout, mark offer closed and attempt next candidate within limits.
13. If conditional/unclear, request clarification or human review.
14. If acceptance, re-check offer expiry, candidate availability, credentials, and shift version.
15. Create approval request containing proposal snapshot and evidence references.
16. Pause workflow.
17. Coordinator approves/rejects.
18. On approval, execute atomic assignment transaction after revalidation.
19. On rejection, try next candidate or escalate.
20. Write audit summary and close workflow.

### Safety invariants
- No ineligible caregiver can be assigned.
- No shift can have more than one active caregiver assignment.
- No caregiver can have overlapping active shifts where prohibited.
- No assignment without human approval in MVP.
- No expired offer can create an assignment.
- No stale approval can commit.
- No duplicate event can create duplicate assignment.
- No agent can bypass domain service checks.

## 2. Human approval workflow

Approval request includes:
- request ID,
- workflow ID,
- proposed action,
- shift and caregiver identifiers,
- proposal version,
- evidence summary,
- compliance result references,
- solver objective breakdown,
- offer acceptance record,
- expiry timestamp.

Coordinator actions:
- approve,
- reject with reason,
- request more information.

On approval:
- authenticate and authorize reviewer,
- verify request still pending,
- verify proposal version unchanged,
- re-run hard constraints,
- execute transaction,
- record immutable decision event.

## 3. Recovery workflow

Failure classification:
- transient: retry with bounded exponential backoff and jitter.
- model output invalid: one constrained repair attempt, then fallback/escalation.
- no eligible candidates: escalate.
- candidate rejection: move to next ranked candidate.
- timeout: expire offer, then next candidate.
- stale approval: create refreshed proposal.
- concurrency conflict: reload state and re-evaluate.
- permission denied: stop and alert; never retry blindly.

Maximum retries and offer attempts are configurable. Default initial demo: maximum 3 candidate offers, maximum 2 transient retries per operation. Human can change configuration.

## 4. Documentation workflow (later)

1. Receive synthetic note.
2. Validate source and authorization.
3. Retrieve relevant approved care-plan context.
4. Extract structured fields.
5. Detect missing/contradictory fields.
6. Generate draft with source references.
7. Require human review.
8. Store only after explicit approval.

## 5. Long-running workflow requirements

- Persist workflow ID and checkpoint.
- Use event-driven resume, not long-running HTTP requests.
- Use timeout jobs for offer expiry.
- Make resume endpoint idempotent.
- Store workflow status in application tables.
- Record every state transition.
- Recover safely after worker restart.
