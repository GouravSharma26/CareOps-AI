# AI, LLM, Prompt, and Memory Design

## 1. Model provider abstraction

Create a provider interface so agents do not depend directly on one vendor SDK. Support one provider first; add a second only when the evaluation requires comparison.

Track provider, model name, model version if available, temperature/config, prompt version, structured schema version, token usage, latency, and error.

Ask the human before enabling paid model use or changing provider billing settings.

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
