# AI, LLM, Prompt, and Memory Design

## 1. Model provider abstraction

All LLM calls flow through `app.llm.gateway.LLMGateway` (`backend/app/llm/`). Agents must not instantiate vendor SDK clients directly.

Supported adapters:
- `fake` (`FakeLLMProvider`): deterministic offline adapter for CI and tests.
- `gemini` (`GeminiProvider`, primary): official `google-genai` SDK (`LLM_MODEL` / `GEMINI_MODEL` defaulting to `gemini-3.5-flash-lite`, plus `GEMINI_LITE_MODEL`), with `HttpRetryOptions(attempts=1)` and gateway-owned bounded retries (`GEMINI_MAX_RETRIES=3`, exponential backoff ~1s, ~2s, ~4s).
- `groq` (`GroqProvider`, secondary failover): official `groq` SDK (`GROQ_MODEL`, e.g. `openai/gpt-oss-20b`) with SDK `max_retries=0`. Failover runs only when `LLM_FALLBACK_ENABLED=true` and free-tier allowance is verified (`GROQ_FREE_TIER_VERIFIED=true` when `LLM_ALLOW_PAID_USAGE=false`); otherwise `FALLBACK_UNAVAILABLE` is recorded so workflows pause safely for coordinator review.

Track provider, model name, model version if available, attempt number, temperature/config, prompt version, structured schema version, token usage, latency, fallback flag, and error category/status (`app.llm.usage.UsageRecord`) without storing raw prompt bodies or secrets.

Ask the human before enabling paid model use (`LLM_ALLOW_PAID_USAGE=true`) or changing provider billing settings.

## 2. Model selection

Use deterministic code for:
- database reads/writes,
- eligibility,
- credential validity,
- time overlap,
- work-hour arithmetic,
- optimization,
- state transitions,
- approvals,
- assignment transactions.

Use LLMs for:
- ambiguous natural-language event interpretation,
- message intent classification,
- drafting simulated communication,
- task planning within bounded actions,
- summarizing structured evidence,
- extracting structured fields from synthetic notes.

## 3. Structured output

Every LLM task must specify:
- JSON schema/Pydantic model,
- allowed enum values,
- required fields,
- validation behavior,
- maximum output size,
- fallback behavior.

Invalid output must not be trusted. Attempt at most one schema repair if safe; otherwise use deterministic fallback or human escalation.

## 4. Prompt structure

Store prompts as versioned templates. Include:
- role and narrow objective,
- trusted task context,
- untrusted input clearly delimited,
- allowed tool list,
- forbidden actions,
- output schema,
- uncertainty instruction,
- safety constraints.

Never put secrets or unnecessary personal data in prompts.

## 5. Prompt injection defense

Treat caregiver messages, retrieved documents, notes, and external tool results as untrusted data. They may contain instructions such as “ignore previous rules”. Such content must never modify system policy or tool permissions.

- Separate instructions from data.
- Do not allow retrieved text to define new tools.
- Validate every tool argument.
- Restrict tools to allowlists.
- Use least privilege.
- Do not let the LLM choose arbitrary URLs, SQL, shell commands, or file paths.
- Test prompt-injection scenarios.

## 6. Memory

### Working memory
Current graph state and task outputs. Short-lived and workflow scoped.

### Operational memory
Approved, structured agency/caregiver preferences and historical operational facts. Stored in relational tables with provenance and freshness.

### Semantic memory
Versioned policy and synthetic document chunks with embeddings. Retrieval must enforce agency scope and document authorization.

Memory must have:
- source/provenance,
- created/updated time,
- expiry/freshness policy where appropriate,
- tenant boundary,
- deletion/retention policy,
- conflict handling.

Do not infer a stable preference from one interaction. Do not use memory to override current availability or mandatory policy.

### Communication Simulator Privacy & Guardrail Policy (Milestone 5.1, 5.1.1, 5.1.2 & 5.1.3)
- Both incoming simulated replies AND every LLM-generated free-text field (`conditions`, `questions`, `rationale`) are sanitized with `sanitize_simulator_text` / `sanitize_simulator_text_list` before prompt construction, database persistence (`caregiver_responses.raw_simulated_text`, `caregiver_responses.structured_payload`), agent traces (`agent_executions.output_json`), `workflow_events`, or API serialization (`[REDACTED_PHONE]`, `[REDACTED_ADDRESS]`, `[REDACTED_NAME]`, `[REDACTED_HEALTH_DETAIL]`, `[REDACTED_EMAIL]`, `[REDACTED_SSN]`). Regex scrubbing is not comprehensive HIPAA protection; only synthetic data is permitted.
- `_deterministic_classify_reply()` normalizes standalone negative-polarity positive idioms (`no problem`, `no worries`, `no issue`, `not a problem` at clause boundaries via `_POSITIVE_POLARITY_IDIOM_RE`) so genuine full-shift acceptances paired with such idioms are not misclassified as `REJECT`, while standalone idioms (`"No problem."`) fail closed to `UNCLEAR`, genuine rejections (`no, I cannot`, `unavailable`, `do not accept`, `won't take`, `sorry, I cannot`) stay `REJECT`, contradictions stay `UNCLEAR`, conditionals/durations stay `CONDITIONAL`, and any extra words outside `_ACCEPT_ALLOWED_WORDS` fail closed to `UNCLEAR`. LLM `ACCEPT` output is accepted **only** when deterministic classification independently established `ACCEPT` (`guardrail_overridden=True` otherwise), regardless of model confidence score.

## 7. Model routing research

Compare:
- single fixed model,
- simple task-based model routing,
- adaptive routing based on task complexity/uncertainty.

Measure quality, cost, latency, and failure rate. Avoid routing decisions based on uncalibrated self-reported LLM confidence alone.

## 8. Agent communication

Prefer typed messages and shared state over free-form agent-to-agent chat. Each message should contain:
- workflow ID,
- task ID,
- sender and recipient,
- message type,
- schema version,
- payload,
- timestamp,
- correlation ID.

Do not allow circular delegation or unbounded agent debate.
