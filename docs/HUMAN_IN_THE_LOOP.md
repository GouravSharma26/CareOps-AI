# Human-in-the-Loop, Escalation, and Autonomy Policy

## 1. Human role

The coordinator is accountable for operational decisions. The system is an assistant that prepares evidence-backed recommendations.

## 2. Mandatory human approval

The following actions always require explicit human approval in this project:
- Final caregiver assignment.
- Any change to an already confirmed schedule.
- Any real outbound message/call (disabled by default).
- Any action involving real personal or health information.
- Any policy override or exception.
- Any unresolved compliance or eligibility ambiguity.

## 3. No-human-needed actions

The system may autonomously:
- ingest synthetic events,
- read synthetic operational data,
- compute candidate rankings,
- run deterministic validations,
- draft simulated messages,
- simulate responses,
- create an approval request,
- generate read-only summaries,
- run tests and evaluation experiments.

## 4. Approval UX

The approval screen must show:
- shift details and urgency,
- candidate identity from synthetic dataset,
- evidence of availability,
- skills and credential validation,
- hard constraint results,
- optimization score and component breakdown,
- communication status,
- offer expiry,
- warnings and unknown data,
- proposal version,
- approve/reject/request-information controls.

Do not use a single unexplained AI score as the only basis for approval.

## 5. Stale approval protection

Approval must be tied to a proposal version and relevant record versions. If shift, availability, credential, agency scheduling policy, or offer facts change after the proposal, approval becomes stale. Before creating or modifying any `ShiftAssignment` in the approval transaction, the backend must re-verify live caregiver status, credentials, skills, availability, weekly hours, and sequential schedule feasibility under row locks rather than assuming a recommendation remains valid indefinitely. The coordinator must review the refreshed proposal.

## 6. Escalation triggers

Escalate when:
- no eligible candidate exists,
- all offers are rejected/expired,
- required data is missing,
- compliance returns UNKNOWN,
- conflicting data is detected,
- retry budget is exhausted,
- agent output remains invalid after repair,
- assignment transaction conflicts repeatedly,
- workflow exceeds maximum duration,
- a user requests a prohibited action.

## 7. Human notification content

Every notification must state:
- what happened,
- what the system attempted,
- current workflow state,
- why human input is needed,
- available safe options,
- deadline/urgency if applicable,
- links/IDs to trace and evidence.

## 8. Antigravity interaction policy

The coding agent must ask the project owner before high-impact architecture, paid services, credentials, public deployment, real external communications, destructive data operations, or use of sensitive data. It must not invent user consent.
