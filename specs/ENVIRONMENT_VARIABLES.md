# Environment Variable Contract

| Variable | Required | Purpose | Secret? |
|---|---:|---|---:|
| APP_ENV | Yes | `local`, `test`, `staging`, or `production` | No |
| APP_NAME | Optional | Application display name | No |
| DATABASE_URL | Yes | Primary PostgreSQL connection (`postgresql+psycopg://...`) | Yes |
| NEON_DATABASE_URL | Optional | Remote Neon PostgreSQL connection for connectivity/hosted checks | Yes |
| REDIS_URL | Yes | Redis connection | Yes |
| AUTH_SECRET_KEY | Yes outside isolated tests | Signing secret (must be >=32 chars and non-dev in staging/production) | Yes |
| AUTH_JWT_ISSUER | Optional | Expected JWT `iss` claim (default `careops-ai`) | No |
| AUTH_JWT_AUDIENCE | Optional | Expected JWT `aud` claim (default `careops-ai-api`) | No |
| AUTH_ACCESS_TOKEN_EXPIRE_MINUTES | Optional | Short-lived JWT access token lifetime in minutes (default `15`, max `120`) | No |
| AUTH_LOGIN_RATE_LIMIT_MAX_ATTEMPTS | Optional | Combined IP+account login attempts allowed per window (default `10`) | No |
| AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS | Optional | Per-IP login attempts allowed per window across accounts (default `25`) | No |
| AUTH_LOGIN_RATE_LIMIT_ACCOUNT_MAX_ATTEMPTS | Optional | Per-account login attempts allowed per window across IPs (default `10`) | No |
| AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS | Optional | Login sliding-window rate-limit interval in seconds (default `60`) | No |
| AUTH_RATE_LIMIT_MAX_KEYS | Optional | Maximum in-memory sliding-window buckets before LRU eviction (default `10000`) | No |
| AUTH_COOKIE_SECURE | Optional (`true` in prod) | Sets `Secure` attribute on session/CSRF cookies (`false` forbidden in production) | No |
| AUTH_COOKIE_SAMESITE | Optional | Cookie `SameSite` policy (`lax` locally; `none` default in staging/production for Pages/Render) | No |
| TRUSTED_PROXY_IPS | Optional | Comma-separated trusted proxy IPs/CIDRs permitted to supply `X-Forwarded-For` | No |
| BOOTSTRAP_ADMIN_EMAIL | For CLI bootstrap | Explicit administrator email used by `python -m app.cli.bootstrap_admin` | No |
| BOOTSTRAP_ADMIN_PASSWORD | For CLI bootstrap | Explicit initial administrator password (`>=12` chars; never defaulted) | Yes |
| BOOTSTRAP_ADMIN_NAME | Optional for CLI | Display name for the bootstrapped administrator | No |
| BOOTSTRAP_ADMIN_AGENCY_SLUG | For CLI bootstrap | Target agency slug for `bootstrap_admin` | No |
| BOOTSTRAP_ADMIN_AGENCY_NAME | Optional for CLI | Agency display name if creating the agency during bootstrap | No |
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
