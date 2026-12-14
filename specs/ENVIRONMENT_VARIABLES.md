# Environment Variable Contract

| Variable | Required | Purpose | Secret? |
|---|---:|---|---:|
| APP_ENV | Yes | local/test/staging/production | No |
| DATABASE_URL | Yes | PostgreSQL connection | Yes |
| REDIS_URL | Yes | Redis connection | Yes |
| AUTH_SECRET_KEY | Yes outside isolated tests | Signing secret | Yes |
| LLM_PROVIDER | Yes for LLM features | Provider adapter selection | No |
| LLM_API_KEY | If live LLM enabled | Provider credential | Yes |
| LLM_MODEL | Yes for live LLM | Model identifier | No |
| LLM_TIMEOUT_SECONDS | Yes | LLM request timeout | No |
| LLM_MAX_RETRIES | Yes | Bounded retry count | No |
| SIMULATOR_MODE | Yes | Keep external communication disabled | No |
| CORS_ORIGINS | Yes | Allowed frontend origins | No |
| OTEL_EXPORTER_OTLP_ENDPOINT | Optional | Trace export endpoint | Maybe |

Never put real values in this document or commit `.env`.
