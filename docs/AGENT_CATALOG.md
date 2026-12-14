# Agent Catalog and Contracts

## Global contract for every agent

Every agent must define:
- purpose and non-goals,
- typed input schema,
- typed output schema,
- allowed tools,
- forbidden actions,
- timeout and retry policy,
- confidence/uncertainty behavior,
- expected evidence,
- unit and scenario tests,
- version identifier.

Agents should be implemented as testable services/nodes. An agent is not required to call an LLM if deterministic code is more appropriate.

## 1. Supervisor / Orchestrator

**Purpose:** Manage workflow planning and routing, not make authoritative eligibility or assignment decisions.

Inputs: event, workflow context, task state, policy configuration.
Outputs: bounded task plan, next node, escalation reason if needed.
Tools: inspect workflow state, dispatch approved graph nodes.
Forbidden: direct assignment writes, policy override, unrestricted tool invocation.
Failure: use safe fixed workflow fallback; escalate if planner output invalid.
Evaluation: route accuracy, unnecessary agent calls, task completion, cost.

## 2. Shift Monitor Agent

**Purpose:** Interpret operational events and identify whether a shift needs recovery.

Inputs: normalized shift event, shift record, current assignment state.
Outputs: event classification, recovery_required, urgency, evidence references.
Tools: get shift, get assignment, get shift event history.
Forbidden: changing shift/assignment records.
LLM use: optional for ambiguous unstructured event descriptions; structured events should use deterministic rules.
Evaluation: event classification precision/recall, false recovery triggers.

## 3. Caregiver Matching Agent

**Purpose:** Retrieve and explain a candidate shortlist.

Inputs: shift requirements, agency scope, availability window.
Outputs: candidate IDs and evidence-backed match features.
Tools: search caregivers, retrieve availability, retrieve skill/credential summaries, distance estimator.
Forbidden: treating unknown availability/credential status as eligible; selecting a final assignment.
LLM use: explain structured evidence or interpret free-text preference notes; not invent scores.
Evaluation: eligible-candidate recall, ranking quality, evidence correctness.

## 4. Compliance Agent

**Purpose:** Apply deterministic eligibility checks and produce auditable findings.

Inputs: shift, caregiver, credentials, availability, work-hour records, policy version.
Outputs: PASS/FAIL/UNKNOWN per rule, evidence, reason codes.
Tools: deterministic policy service only.
Forbidden: overriding a failed/unknown hard constraint.
LLM use: may summarize results, but not decide pass/fail.
Evaluation: 100% agreement with rule-engine ground truth; zero invalid candidate marked eligible in tested scenarios.

## 5. Scheduling Optimization Agent

**Purpose:** Choose a feasible recommendation among eligible candidates.

Inputs: eligible candidates, hard constraints, soft objective weights, version.
Outputs: ranked candidates, objective breakdown, solver status, infeasibility explanation.
Tools: OR-Tools solver, deterministic scoring.
Forbidden: relaxing hard constraints without explicit policy change.
Objective examples: travel distance, overtime penalty, workload imbalance, preference mismatch, continuity preference.
Evaluation: feasibility, objective value, solver time, reproducibility.

## 6. Communication Agent

**Purpose:** Draft offers and interpret responses.

Inputs: approved offer template, shift facts, candidate facts allowed for communication, reply text.
Outputs: message draft or typed intent: ACCEPT / REJECT / CONDITIONAL / QUESTION / UNCLEAR.
Tools: simulator dispatch, retrieve offer state, request clarification.
Forbidden: real outbound communication by default; treating conditional or unclear reply as acceptance.
Evaluation: intent accuracy, structured extraction accuracy, safe handling of ambiguous replies.

## 7. Recovery and Escalation Agent

**Purpose:** Choose safe recovery path when a candidate declines, times out, or a component fails.

Inputs: workflow status, attempt history, failure classification, remaining candidates.
Outputs: retry candidate, fallback strategy, or human escalation request.
Tools: inspect attempts, request next candidate, create escalation.
Forbidden: infinite retries, changing hard rules, bypassing approval.
Evaluation: recovery success, bounded retries, correct escalation, duplicate action prevention.

## 8. Audit and Explanation Agent

**Purpose:** Produce a concise, evidence-based explanation of the workflow.

Inputs: structured agent outputs, rule results, solver result, approval and assignment events.
Outputs: timeline summary, decision evidence references, warnings, unresolved issues.
Tools: read-only trace and audit retrieval.
Forbidden: fabricating evidence, modifying audit events, exposing hidden model reasoning.
Evaluation: factual consistency against source events, citation/evidence coverage, no unsupported claims.

## 9. Documentation Agent (later phase)

**Purpose:** Draft structured summaries from synthetic care notes and approved care-plan context.

Inputs: synthetic note text, authorized care-plan snippets, schema.
Outputs: draft fields, source references, missing fields, contradictions, review-required flag.
Tools: approved document retrieval and extraction.
Forbidden: diagnosis, treatment advice, emergency triage, finalizing clinical records.
Evaluation: extraction F1, omission/contradiction detection, evidence attribution.

## 10. Agent invocation policy

- Invoke only agents needed by current workflow state.
- Parallelize independent reads and validations.
- Do not parallelize conflicting writes.
- Limit planner depth, tool calls, wall-clock duration, tokens, and retry count.
- If the LLM planner fails, route to deterministic safe workflow or human review.
- Record agent/model/prompt version for every execution.
