# Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| LLM hallucinated facts | Unsafe recommendation | Evidence-backed tools; deterministic validation |
| Prompt injection | Tool misuse | Untrusted-input isolation, allowlists, schema validation |
| Duplicate event | Duplicate workflow/action | Idempotency keys and unique constraints |
| Concurrent assignment | Double booking | Transactions, locks, constraints, revalidation |
| Stale approval | Incorrect assignment | Proposal version and revalidation |
| Worker crash | Lost workflow | Persistent checkpoint and event/outbox pattern |
| Provider outage | Workflow unavailable | Timeouts, bounded retry, fallback/escalation |
| Excessive agent calls | High cost/latency | Budgets, planner limits, evaluation |
| Weak research novelty | No publishable contribution | Literature review and controlled baselines |
| Synthetic data unrealistic | Limited external validity | Document assumptions and scenario coverage |
| Scope creep | Incomplete MVP | Prioritize primary vertical slice |
| Sensitive data introduced | Privacy/security risk | Synthetic-only default and human approval gate |
| Unsupported compliance claim | Legal/reputation risk | Never claim certification/compliance without assessment |
| Host port conflicts on local Docker | Container bind failure on default 5432/8000 | Parameterized host ports in `docker-compose.yml` via `.env` overrides |
| Gemini preview/flash upstream 503/504 spikes | Single model ID unavailable under demand | Configurable `GEMINI_MODEL` + `GEMINI_LITE_MODEL`, bounded retries, `HttpRetryOptions(attempts=1)` |
| Neon free-tier cold start (~6-7s) | Initial DB connection latency/timeout | `pool_pre_ping=True`, `connect_timeout=10`, conservative pooling, SSL `require` |
| `btree_gist` extension dependency | Migration failure if extension unavailable | `CREATE EXTENSION IF NOT EXISTS btree_gist` in Alembic `0001`; verified on Postgres 16 |
| Integration test DB recreation | Accidental reset of remote DB | Integration harness strictly rejects Neon/SSL or non-local hosts |
| Concurrent seed race / silent drift | Duplicate seed error or mismatched dataset | `pg_advisory_xact_lock`, `ON CONFLICT DO NOTHING`, and `seed_runs` checksum/config validation |
| Deleting entities with audit events | Lost immutable event trail | `ON DELETE RESTRICT` on `shift_events` and soft-status lifecycle (`inactive`/`archived`) |
| Single-process login rate limiter | Per-worker counter in multi-replica API | Acceptable for local/single-worker Milestone 2.1 with independent IP, account, and `(IP, account)` keys + LRU `AUTH_RATE_LIMIT_MAX_KEYS` bound + `TRUSTED_PROXY_IPS`; move sliding window to Redis for multi-worker scaling |
| Concurrent idempotent cancel/update races | Duplicate events or stale overwrites | `pg_advisory_xact_lock` + `idempotency_records` SHA-256 request verification + DB conditional `UPDATE ... WHERE version = expected_version` across all versioned updates and `FOR UPDATE` shift-assignment lock |
| Spoofed `X-Forwarded-For` or insecure production cookies | Rate-limit bypass or XSS/CSRF session exposure | Ignore `X-Forwarded-For` unless peer matches `TRUSTED_PROXY_IPS`; `HttpOnly` + `Origin` + `X-CSRF-Token` cookies, raw JWT omitted on browser logins, `Cache-Control: no-store`, startup block on `Secure=false` / `http://` CORS in production |
| Cross-site Pages/Render third-party cookie blocking | Browser privacy controls (e.g., Safari ITP or strict third-party cookie blocking) may block `SameSite=None` cookies across `*.pages.dev` and `*.onrender.com` | Documented Milestone 2.1 limitation; production browser compatibility is unverified until tested on deployed domains (mitigation: map API under a shared eTLD+1 custom subdomain or BFF reverse proxy) |
| Synthetic region travel matrix & unmapped regions | Real-world travel time variance or unknown synthetic regions | `estimate_region_travel` and `SEQUENTIAL_TRAVEL_FEASIBILITY` fail closed (`unknown` -> ineligible) on unmapped routes unless explicitly configured; directional times (`agency_settings["region_distances"]`) remain a synthetic static matrix, not live road routing |
| Stale or concurrent scheduling proposals | Duplicate active proposals or generation against stale shift/credential policies | Migration `0006` enforces `uq_sched_rec_one_active_per_shift` in PostgreSQL; `SchedulingService` locks shifts `FOR UPDATE`, verifies live `shift.version` and `credential_policy_hash` before atomic commit, and supersedes active proposals when credential requirements change |
| Caregiver reply prompt-injection or premature confirmation | Malicious or ambiguous caregiver reply tricks classifier into `ACCEPT`, promotes `UNCLEAR` to `approval_pending`, bypasses clarification, or leaks PII | `offers` enforces `channel IN ('simulator')` and `uq_offers_one_accepted_per_workflow`; `CommunicationAgent` strips/flags prompt-injection patterns fail-closed to `UNCLEAR`, permits LLM `ACCEPT` only when deterministic classification is already `ACCEPT` (`guardrail_overridden=True` otherwise), `sanitize_simulator_text` redacts phones/addresses/names/health details before LLM/DB/traces, and `clarification_pending` (`0011`) blocks subsequent dispatches with `409 CLARIFICATION_REQUIRED` until explicit coordinator resolution (`/resolve-clarification`), keeping zero `ShiftAssignment` confirmation |
