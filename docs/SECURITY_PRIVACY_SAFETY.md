# Security, Privacy, and Safety Requirements

## 1. Data classification

- Public: docs and synthetic aggregate metrics.
- Internal: architecture, configuration, non-secret logs.
- Confidential: credentials, tokens, infrastructure configuration.
- Sensitive: real personal, patient, health, employment, or location data.

The default project must contain synthetic data only.

## 2. Authentication and authorization (Hardened in Milestone 2.1)

- Use JWT (`HS256`) short-lived access tokens (`AUTH_ACCESS_TOKEN_EXPIRE_MINUTES=15`, max `120`) with validated `iss` (`AUTH_JWT_ISSUER`) and `aud` (`AUTH_JWT_AUDIENCE`) claims, backed by PostgreSQL `user_sessions` revocation/expiry validation.
- Hash passwords exclusively with Argon2id (`argon2-cffi`); login executes constant-path dummy Argon2id verification when an account does not exist and returns generic `"Invalid email or password"` failures across nonexistent, inactive, and wrong-password attempts.
- Browser authentication uses `HttpOnly` session cookies (`careops_session`) with `Secure=true` and `SameSite=None` in production/staging (`SameSite=Lax` locally over HTTP), paired with trusted `Origin`/`Referer` validation and session-bound HMAC-SHA256 `X-CSRF-Token` verification on all state-changing cookie requests. Browser logins (`delivery_mode="cookie"` or requests carrying an `Origin` header) omit the raw JWT from the JSON body, and all `/api/v1/auth*` and `/api/v1/users*` responses emit `Cache-Control: no-store, no-cache, must-revalidate, private` and `Pragma: no-cache`. Production configuration explicitly forbids `AUTH_COOKIE_SECURE=false`, `SameSite=None` without `Secure`, wildcard CORS, or non-`https://` `CORS_ORIGINS`.
- Cross-site limitation: browsers with aggressive third-party cookie blocking (such as Safari ITP or strict privacy modes) may block `SameSite=None` cookies between distinct `*.pages.dev` and `*.onrender.com` origins; production browser compatibility must be verified on the actual deployed domains (or unified under a shared parent domain).
- Browser JavaScript never persists JWTs in `sessionStorage` or `localStorage`; React recovers the session-bound CSRF token after reload via `GET /auth/me` using the `HttpOnly` cookie.
- Enforce role-based access control via FastAPI dependencies (`admin`, `coordinator`, `researcher`).
- Disable public self-registration; provision initial agency administrators only via explicit `python -m app.cli.bootstrap_admin` reading `BOOTSTRAP_ADMIN_*` environment variables (minimum 12-character password, no fixed default password).
- Verify agency/tenant scope solely from the authenticated server session/JWT (`principal.agency_id`), ignoring any `agency_id` supplied by clients.
- Apply independent sliding-window login rate limiting (`429 RATE_LIMITED`) across client IP, normalized account, and `(IP, account)` keys; arbitrary `X-Forwarded-For` headers are ignored unless the immediate peer IP belongs to configured `TRUSTED_PROXY_IPS` CIDRs.
- Revoke active user sessions immediately on `/auth/logout` (also clearing cookies) or user deactivation.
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
- **Simulator data-retention and redaction policy (Milestone 5.1)**:
  - Outbound simulated offers (`offers`) and inbound simulated caregiver replies (`caregiver_responses`) are synthetic-only (`channel IN ('simulator')`).
  - Before prompt construction, PostgreSQL persistence, agent trace emission, or API serialization, `sanitize_simulator_text` and `sanitize_simulator_text_list` (`backend/app/observability/privacy.py`) scrub embedded credentials/API keys, SSNs (`[REDACTED_SSN]`), emails (`[REDACTED_EMAIL]`), phone numbers (`[REDACTED_PHONE]`), street addresses & PO boxes/postal codes (`[REDACTED_ADDRESS]`), contextual person names (`[REDACTED_NAME]`), and configured health/clinical terms (`[REDACTED_HEALTH_DETAIL]`) across both the raw caregiver reply AND every LLM-generated free-text field (`conditions`, `questions`, `rationale`).
  - `caregiver_responses.raw_simulated_text` retains only the scrubbed representation and `caregiver_responses.structured_payload` stores sanitized `conditions`/`questions`/`rationale` alongside `redacted_categories` and `retention_policy="simulator_scrubbed_no_unnecessary_pii"`; `agent_executions.output_json` omits raw reply echoes and `workflow_events` record structured IDs/intents only.
  - **Honest limitations**: deterministic regex scrubbing is a baseline defense-in-depth guardrail for synthetic workflows and does NOT constitute comprehensive healthcare or HIPAA de-identification. Un-cued lowercase person names, unfamiliar international address formats, and rare/misspelled clinical conditions outside `_HEALTH_DETAIL_RE` are not caught by regex alone; strict synthetic-data-only discipline remains mandatory.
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
