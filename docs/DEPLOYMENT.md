# Local Development and Deployment

## 1. Local development

Use Docker Compose for:
- PostgreSQL,
- Redis,
- backend API,
- workflow worker,
- background worker,
- frontend.

Keep local setup reproducible and documented.

## 2. Environment variables

Create `.env.example` with names and safe placeholders (canonical reference: `specs/ENVIRONMENT_VARIABLES.md`):
- `APP_ENV`, `APP_NAME`
- `DATABASE_URL`, `NEON_DATABASE_URL`
- `REDIS_URL`, `AUTH_SECRET_KEY`
- `LLM_PROVIDER`, `LLM_MODEL`, `LLM_FALLBACK_PROVIDER`, `LLM_FALLBACK_ENABLED`
- `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MAX_CALLS_PER_WORKFLOW`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_ALLOW_PAID_USAGE`
- `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_LITE_MODEL`
- `GROQ_API_KEY`, `GROQ_MODEL`
- `SIMULATOR_MODE`, `CORS_ORIGINS`, `OTEL_EXPORTER_OTLP_ENDPOINT`

Do not put actual credentials in `.env.example`. `.env` must be ignored by git. Local Docker PostgreSQL continues using local `DATABASE_URL`; hosted deployments point `DATABASE_URL` at Neon with `sslmode=require`.

## 3. Default safety configuration

- `SIMULATOR_MODE=true`
- External messaging disabled.
- Synthetic data seed enabled only in development.
- Debug mode disabled outside local development.
- Database not publicly exposed.
- LLM spending limits configured where provider supports them.

## 4. CI pipeline

1. Install dependencies.
2. Format/lint.
3. Type-check.
4. Run unit tests.
5. Start test database and Redis.
6. Run migrations.
7. Run integration tests.
8. Build frontend.
9. Run security/dependency checks.
10. Build container images.

Do not deploy automatically to production without human approval.

## 5. Deployment sequence

- Local development.
- Test/staging environment with synthetic data.
- Manual review of environment and access controls.
- Human approval for paid resources and public deployment.
- Deploy API, worker, database, Redis, frontend.
- Verify health, migrations, queue processing, workflow smoke test.
- Monitor logs and metrics.

## 6. Backup and recovery

Document backup schedule and restore procedure before storing any non-disposable data. Test restore in a separate environment. Destructive reset requires human approval.
