# Free-Tier Limitations and Observed Operational Constraints

This document records actual free-tier/prototype limits observed during Milestone 0.5 integration and verification.

## 1. Google Gemini Free Tier
- **Rate limits & upstream spikes:** Preview and newly released models (observed on `gemini-3.8-flash` during Milestone 0.5 live verification) can return `503 UNAVAILABLE` ("currently experiencing high demand") or `504 DEADLINE_EXCEEDED` under load.
- **Lite tier availability:** `gemini-3.5-flash-lite` responded cleanly (~4.4s latency) for lightweight structured JSON generation.
- **Mitigations implemented:**
  - Configurable `GEMINI_MODEL` / `LLM_MODEL` (initial primary set to verified `gemini-3.5-flash-lite` rather than congested `gemini-3.8-flash`) and `GEMINI_LITE_MODEL`.
  - Per-request timeout (`LLM_TIMEOUT_SECONDS=25`), single-attempt SDK HTTP setting (`HttpRetryOptions(attempts=1)`), gateway-owned retries (`GEMINI_MAX_RETRIES=3`, `GEMINI_BUSY_BACKOFF_BASE_SECONDS=1` → ~1s, ~2s, ~4s bounded by `LLM_WORKFLOW_DEADLINE_SECONDS`), and hard per-workflow call caps (`LLM_MAX_CALLS_PER_WORKFLOW=3`).
  - Exhausted daily/account `429` (`QUOTA_EXHAUSTED`) skips remaining retries and routes immediately to verified free-tier fallback or coordinator escalation.
  - `LLM_ALLOW_PAID_USAGE=false` flag and `max_output_tokens` cap (`LLM_MAX_OUTPUT_TOKENS`).

## 2. Groq Free Tier
- **Model availability:** `openai/gpt-oss-20b` is active (`131,072` context window) and responded in ~535ms for structured output verification.
- **Quota caution:** Groq free-tier accounts enforce strict RPM/RPD/TPM limits, and a valid API key alone does not prove free allowance for every model.
- **Mitigations implemented:**
  - While `LLM_ALLOW_PAID_USAGE=false`, fallback to Groq runs only if `GROQ_FREE_TIER_VERIFIED=true` and `GROQ_MODEL` is in `GROQ_VERIFIED_FREE_MODELS` without exhausted free allowance; otherwise `LLMGateway` blocks the call, records `FALLBACK_UNAVAILABLE`, notifies the coordinator, and preserves resumable workflow state.
  - `max_retries=0` on the SDK client so `LLMGateway` enforces total call/retry budgets.

## 3. Neon PostgreSQL Free Tier
- **Scale-to-zero cold starts:** Idle Neon computes suspend automatically; initial `SELECT 1` after suspension took ~6.7s (`6739ms`) including TLS handshake and wake-up.
- **TLS/SSL & pooling:** Neon pooler endpoints (`*.aws.neon.tech`) require `sslmode=require` and `channel_binding=require` and benefit from `pool_pre_ping=True` with conservative pool sizes (`pool_size=5`, `max_overflow=5`, `pool_recycle=1800`).
- **Separation of local vs remote:** Local Docker PostgreSQL stays on `DATABASE_URL`; Neon is configured separately via `NEON_DATABASE_URL` locally (or `DATABASE_URL` in hosted staging/production).

## 4. CI & Automated Testing Policy
- CI and default `pytest` suites must use `FakeLLMProvider` and mocked SDK/database tests only.
- Live provider/Neon tests are strictly opt-in (`CAREOPS_RUN_LIVE_TESTS=1`) to avoid quota burn, flakiness from upstream spikes, and credential exposure.
