# LLM Provider Guide

All model calls in CareOps AI must flow through `app.llm.gateway.LLMGateway` (`backend/app/llm/gateway.py`). Agents must never instantiate vendor SDK clients directly.

## 1. Architecture

```text
Agent / Service
   │
   ▼
LLMGateway (budget check, deadline cap, retries, free-tier gate, failover, OTel span, usage)
   │
   ├──► FakeLLMProvider (`fake`, offline deterministic, CI default)
   ├──► GeminiProvider (`gemini`, official `google-genai` SDK; max 1 + 3 retries = 4 attempts)
   └──► GroqProvider (`groq`, official `groq` SDK; automatic failover when free-tier verified)
```

## 2. Gemini Retry & Automatic Groq Failover Policy

1. **Primary execution:** Gemini runs the initial request (`attempt_number = 1`) using `HttpRetryOptions(attempts=1)` so the SDK never performs hidden extra retries.
2. **Bounded retries (`GEMINI_MAX_RETRIES=3`):** On retryable errors (`503 UNAVAILABLE`, `504 DEADLINE_EXCEEDED`, `408`, network timeouts, temporary connection failures, or transient per-minute `429` rate limits), `LLMGateway` retries up to 3 additional times (maximum 4 Gemini attempts) using exponential backoff with jitter (`GEMINI_BUSY_BACKOFF_BASE_SECONDS=1` → ~1s, ~2s, ~4s) or `Retry-After` when provided.
3. **Workflow deadline precedence:** Total workflow deadline (`LLM_WORKFLOW_DEADLINE_SECONDS` / `request.workflow_deadline_seconds`) always caps attempt timeouts and retry sleep delays.
4. **Immediate non-retryable routing:**
   - Permanent client errors (`400`, `401`, `403`, `404`, `422`, invalid schema/model) do **not** retry and do **not** fall back to Groq.
   - Exhausted Gemini daily/account quota `429` (`QUOTA_EXHAUSTED`) skips remaining Gemini retries and fails over immediately.
5. **Groq automatic failover & free-tier gate:**
   - When Gemini exhausts retries or hits `QUOTA_EXHAUSTED`, and `LLM_FALLBACK_ENABLED=true`, `LLMGateway` checks free-tier eligibility before calling Groq (`max_retries=0` on SDK).
   - While `LLM_ALLOW_PAID_USAGE=false`, Groq fallback only runs when `GROQ_FREE_TIER_VERIFIED=true` and `GROQ_MODEL` is in `GROQ_VERIFIED_FREE_MODELS` without exhausted free allowance; otherwise it records `FALLBACK_UNAVAILABLE` (`coordinator_notification_required=True`, `workflow_resumable=True`) and refuses to issue a potentially billable call.
   - Tool parameter schemas (including uppercase Gemini schema types) are translated to Groq's JSON Schema format, and returned structured output is strictly validated with Pydantic. Tool calls are never executed without deterministic backend validation and authorization.
   - If Groq succeeded after Gemini failed, `response.provider` is recorded as `"groq"`, `response.model` as the Groq model used, and `response.fallback_used=True`.

## 3. Supported Providers

- **`fake` (`FakeLLMProvider`):** Zero credentials/network, deterministic text/structured/tool responses, `simulator_mode=True`.
- **`gemini` (`GeminiProvider`):** `google-genai` SDK; default primary model `gemini-3.5-flash-lite` (configurable via `LLM_MODEL` / `GEMINI_MODEL`).
- **`groq` (`GroqProvider`):** `groq` SDK; default fallback model `openai/gpt-oss-20b` (configurable via `GROQ_MODEL`).
