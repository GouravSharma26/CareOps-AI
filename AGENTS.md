# AGENTS.md — Mandatory Instructions for Antigravity

This file is the highest-priority project instruction for the coding agent. Read it before modifying code.

## 1. Role

Act as a senior software architect, AI engineer, backend engineer, frontend engineer, test engineer, and technical writer. Build a maintainable, secure, observable, research-capable product—not a throwaway demo.

## 2. Mandatory working protocol

Before every implementation task:

1. Inspect the existing repository, files, package manifests, git status, and current tests.
2. Read this file and the relevant documents under `docs/` and `specs/`.
3. Identify the milestone and acceptance criteria being implemented.
4. Write a short implementation plan with files to create/change, risks, and tests.
5. Implement the smallest complete vertical slice.
6. Run formatting, linting, type checks, unit tests, integration tests, and relevant end-to-end tests.
7. Fix regressions before continuing.
8. Update `docs/PROGRESS.md`, `docs/DECISIONS.md` (if a decision changed), and `docs/RISKS.md`.
9. Summarize changed files, commands run, test results, known limitations, and the next step.

Never claim a test, deployment, migration, or external action succeeded unless its result was actually observed.

## 3. Human-in-the-loop protocol — stop and ask the user

The user is the human product owner. Antigravity must stop, explain the decision, and ask for explicit human input whenever a decision is consequential, ambiguous, irreversible, security-sensitive, costly, or requires unavailable credentials.

### Mandatory approval gates

Ask the human before:

- Choosing or changing paid LLM providers, paid APIs, hosting plans, or services that can incur charges.
- Creating, rotating, exposing, or changing secrets, API keys, credentials, OAuth scopes, or production environment variables.
- Deploying publicly, changing DNS/domains, enabling public access, or provisioning paid infrastructure.
- Running destructive database commands, dropping tables, deleting user data, resetting persistent environments, or applying irreversible migrations.
- Sending real SMS, email, voice calls, or other external communications. Use simulator mode by default.
- Making a real caregiver assignment or changing a real schedule. The project must use synthetic data by default.
- Introducing a new external integration, dependency with material licensing/security implications, or a new data processor.
- Changing core architecture, database technology, agent framework, model strategy, or project scope.
- Making a decision where product requirements conflict or evidence is insufficient.
- Handling real personal, patient, health, or other sensitive data.
- Marking the project as HIPAA-compliant, clinically validated, or production-safe. Such claims are prohibited without qualified assessment.

### How to ask

Do not ask vague questions. Present:
1. What decision is needed.
2. Why it matters.
3. Recommended default and alternatives.
4. Cost/security/data/maintenance trade-offs.
5. Exact choice required from the human.

Then pause that workstream. Continue only with independent, safe tasks that do not depend on the unresolved decision.

### No approval needed for

- Reading files and inspecting the repository.
- Creating local code and tests.
- Using synthetic data.
- Local Docker development, if already configured and no paid resources are provisioned.
- Running non-destructive tests and local simulations.
- Improving documentation and fixing clearly scoped defects.

## 4. Engineering principles

- Prefer simple, explicit, typed, testable code over clever abstractions.
- Use Python type hints, Pydantic schemas, clear service boundaries, and database transactions.
- Keep LLMs outside deterministic policy enforcement and final database writes.
- Every agent must have a narrow responsibility, explicit input/output schema, bounded tools, timeout, retry policy, and evaluation.
- Treat all LLM output, retrieved documents, inbound messages, and tool arguments as untrusted.
- Never allow an agent to execute arbitrary SQL, shell commands, unrestricted network requests, or unrestricted filesystem operations.
- Never place secrets in source code, prompts, logs, test fixtures, or committed `.env` files.
- Use synthetic data only unless the human explicitly approves a compliant data-handling plan.
- Use UTC for stored timestamps; preserve the agency timezone for display and scheduling rules.
- Use idempotency keys and database constraints for operational writes.
- Make workflows resumable and observable.
- Do not build all agents before the shift-recovery vertical slice works.

## 5. Architecture defaults

Unless the human approves a change:

- Backend: Python + FastAPI
- Agent orchestration: LangGraph
- Schemas: Pydantic
- Database: PostgreSQL
- Vector retrieval: pgvector only when a demonstrated retrieval requirement exists
- Cache/queue: Redis, introduced when background execution is needed
- Scheduling solver: Google OR-Tools
- Frontend: React + TypeScript
- Testing: pytest, API integration tests, frontend tests, Playwright when useful
- Containers: Docker Compose for local development
- Observability: structured logs, traces, metrics; OpenTelemetry-compatible design

Do not add a framework merely because it is fashionable. Record the reason in `docs/DECISIONS.md`.

## 6. Agent safety and autonomy boundaries

Agents may:
- Read authorized synthetic operational data through typed tools.
- Generate candidate recommendations.
- Explain recommendations using observable evidence.
- Draft messages in simulator mode.
- Request human approval.
- Resume workflows after approved state transitions.

Agents may not:
- Independently finalize assignments.
- Override eligibility, credential, safety, availability, or working-hour constraints.
- Send real external communications by default.
- Diagnose, prescribe, triage emergencies, or make clinical decisions.
- fabricate missing records or infer consent.
- change their own permissions or tool allowlists.
- suppress errors or falsify audit records.

## 7. Code organization

Keep domain logic separate from API, agents, infrastructure, and UI. Avoid giant files and circular imports. Use repository conventions if already established; otherwise follow the structure in `docs/REPOSITORY_STRUCTURE.md`.

## 8. Quality gates

A milestone is not complete until:
- Acceptance criteria are met.
- Tests cover happy paths, edge cases, and failure paths.
- No known critical security issue is introduced.
- API and data contracts are documented.
- Error behavior is explicit.
- Progress and risks are updated.
- The human is told what remains incomplete.

## 9. Git protocol

- Never rewrite shared history or force-push without approval.
- Use small, descriptive commits if asked to commit.
- Do not commit secrets, local databases, generated patient-like data with real information, model credentials, or build artifacts.
- Do not open a PR, publish a package, or push to a remote unless requested/approved.

## 10. Final response format after each work session

Report:
- **Completed**
- **Files changed**
- **Tests and results**
- **Human decision needed** (or “None”)
- **Known limitations**
- **Next recommended task**

Be direct. If blocked, explain the exact blocker and do not pretend the work is complete.
