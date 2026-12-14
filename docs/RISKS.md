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
| Docker daemon unavailable locally | Cannot verify live container startup | Validate `docker compose config`; document local Docker Desktop startup requirement |
