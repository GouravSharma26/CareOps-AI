# Security, Privacy, and Safety Requirements

## 1. Data classification

- Public: docs and synthetic aggregate metrics.
- Internal: architecture, configuration, non-secret logs.
- Confidential: credentials, tokens, infrastructure configuration.
- Sensitive: real personal, patient, health, employment, or location data.

The default project must contain synthetic data only.

## 2. Authentication and authorization (Implemented in Milestone 2)

- Use JWT (`HS256`) short-lived access tokens (`AUTH_ACCESS_TOKEN_EXPIRE_MINUTES`) backed by server-side `user_sessions` revocation/expiry validation in PostgreSQL.
- Hash passwords exclusively with Argon2id (`argon2-cffi`); never store plaintext passwords or expose `password_hash` in schemas/logs.
- Enforce role-based access control via FastAPI dependencies (`admin`, `coordinator`, `researcher`).
- Disable public self-registration; provision initial agency administrators only via explicit `python -m app.cli.bootstrap_admin` reading `BOOTSTRAP_ADMIN_*` environment variables (minimum 12-character password, no fixed default password).
- Verify agency/tenant scope solely from the authenticated server session/JWT (`principal.agency_id`), ignoring any `agency_id` supplied by clients.
- Apply sliding-window login rate limiting (`429 RATE_LIMITED`) and revoke active user sessions immediately on `/auth/logout` or user deactivation.
- Never rely only on frontend route protection.

## 3. Secrets

- Use environment variables or a secret manager.
- Commit `.env.example` with placeholders only.
- Ignore `.env`, keys, tokens, database dumps, and local secret files.
- Redact authorization headers and provider keys from logs.
- Ask human before configuring production secrets.

## 4. API security

- Validate request bodies and query parameters.
- Apply rate limits to expensive operations.
- Limit payload sizes.
- Set CORS allowlist.
- Use secure cookies/token handling as appropriate.
- Protect webhook endpoints with signatures when external providers are later enabled.
- Avoid verbose production error messages.

## 5. Database security

- Use least-privilege database roles.
- Use parameterized queries/ORM.
- Enforce tenant scoping.
- Consider PostgreSQL row-level security for stronger tenant isolation.
- Encrypt backups and restrict access.
- Do not expose database ports publicly.

## 6. AI security

- Prompt injection tests.
- Tool allowlists.
- Strict schemas.
- Bounded execution and token budgets.
- No arbitrary code/SQL execution.
- No hidden side-effect tools.
- Validate model output with deterministic rules.
- Maintain model and prompt version history.

## 7. Safety boundaries

This is not a clinical decision support system. It must not diagnose, prescribe, triage emergencies, or make care decisions. Documentation outputs are drafts requiring human review.

The prototype does not establish legal/regulatory compliance. Do not claim HIPAA compliance. If real data or real users are contemplated, stop and ask for a qualified privacy/security/legal assessment and a human-approved plan.

## 8. Audit and retention

- Record privileged actions and approvals.
- Avoid recording raw sensitive text when not required.
- Define configurable retention for synthetic data and logs.
- Make audit events append-only at application level.
- Never allow agents to delete or rewrite audit history.

## 9. Threat model checklist

- Unauthorized cross-agency access.
- Prompt injection via caregiver response.
- Tool misuse or privilege escalation.
- Secret leakage in logs.
- Duplicate assignment race.
- Replay of webhook/event.
- Stale approval.
- Malicious uploaded document.
- LLM provider outage.
- Denial of service through expensive agent loops.
- Insecure CORS/auth configuration.
