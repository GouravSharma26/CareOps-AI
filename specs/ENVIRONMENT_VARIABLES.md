# Environment Variable Contract

| Variable | Required | Purpose | Secret? |
|---|---:|---|---:|
| APP_ENV | Yes | `local`, `test`, `staging`, or `production` | No |
| APP_NAME | Optional | Application display name | No |
| DATABASE_URL | Yes | Primary PostgreSQL connection (`postgresql+psycopg://...`) | Yes |
| NEON_DATABASE_URL | Optional | Remote Neon PostgreSQL connection for connectivity/hosted checks | Yes |
| REDIS_URL | Yes | Redis connection | Yes |
| AUTH_SECRET_KEY | Yes outside isolated tests | Signing secret (must be >=32 chars and non-dev in staging/production) | Yes |
| LLM_PROVIDER | Yes | Primary LLM adapter (`fake`, `gemini`, or `groq`) | No |
| LLM_MODEL | Yes | Default model identifier (used when provider-specific model is unset) | No |
| LLM_FALLBACK_PROVIDER | Optional | Fallback LLM adapter (`fake`, `gemini`, or `groq`) | No |
| LLM_FALLBACK_ENABLED | Yes | Enable/disable fallback routing (free-tier gate applies when `LLM_ALLOW_PAID_USAGE=false`) | No |
| LLM_TIMEOUT_SECONDS | Yes | Per-request LLM timeout in seconds | No |
| LLM_MAX_RETRIES | Yes | Bounded transient retry count for non-Gemini providers | No |
| LLM_WORKFLOW_DEADLINE_SECONDS | Optional | Total per-request workflow deadline precedence cap (seconds) | No |
| LLM_MAX_CALLS_PER_WORKFLOW | Yes | Hard call-count budget per workflow | No |
| LLM_MAX_OUTPUT_TOKENS | Yes | Maximum output token cap per request | No |
| LLM_ALLOW_PAID_USAGE | Yes | Safety flag acknowledging paid-tier usage (`false` by default) | No |
| GEMINI_API_KEY | When `gemini` enabled | Google Gemini API key (`SecretStr`) | Yes |
| GEMINI_MODEL | Optional | Primary Gemini model ID override | No |
| GEMINI_LITE_MODEL | Optional | Lighter Gemini model ID for simple tasks | No |
| GEMINI_MAX_RETRIES | Optional | Additional Gemini attempts after initial request (`3` => max 4 attempts) | No |
| GEMINI_BUSY_BACKOFF_BASE_SECONDS | Optional | Exponential backoff base delay for Gemini busy retries (`1` => ~1s, ~2s, ~4s) | No |
| GROQ_API_KEY | When `groq` enabled | Groq API key (`SecretStr`) | Yes |
| GROQ_MODEL | Optional | Groq model ID | No |
| GROQ_FREE_TIER_VERIFIED | Optional | Explicit confirmation that `GROQ_MODEL` is verified free-tier (`false` by default) | No |
| GROQ_VERIFIED_FREE_MODELS | Optional | Comma-separated allowlist of Groq models verified free-tier | No |
| SIMULATOR_MODE | Yes | Keep external communication disabled (`true` in prototype) | No |
| CORS_ORIGINS | Yes | Allowed frontend origins (comma-separated) | No |
| OTEL_EXPORTER_OTLP_ENDPOINT | Optional | Trace export endpoint | Maybe |
| POSTGRES_HOST_PORT | Optional | Local Docker Compose Postgres host port override | No |
| REDIS_HOST_PORT | Optional | Local Docker Compose Redis host port override | No |
| API_HOST_PORT | Optional | Local Docker Compose API host port override | No |
| FRONTEND_HOST_PORT | Optional | Local Docker Compose frontend host port override | No |

Never put real values in this document or commit `.env`.
