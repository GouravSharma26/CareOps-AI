# CareOps AI — Antigravity Project Pack

**Purpose:** This repository specification guides an AI coding agent (Antigravity) to design, implement, test, document, and deploy CareOps AI as a high-end, research-oriented multi-agent home-care operations prototype.

> CareOps AI is an independent educational/research prototype inspired by operational problems in home care. It is not MapleCare's product, does not use MapleCare proprietary information, and must not claim affiliation or regulatory compliance.

## Start here

1. Read [`AGENTS.md`](AGENTS.md) completely.
2. Read [`docs/PRODUCT_REQUIREMENTS.md`](docs/PRODUCT_REQUIREMENTS.md).
3. Read [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
4. Read [`docs/HUMAN_IN_THE_LOOP.md`](docs/HUMAN_IN_THE_LOOP.md).
5. Read [`docs/IMPLEMENTATION_ROADMAP.md`](docs/IMPLEMENTATION_ROADMAP.md).
6. Implement only the next milestone. Do not generate the entire application in one pass.
7. Keep `docs/DECISIONS.md`, `docs/PROGRESS.md`, and `docs/RISKS.md` current.

## What is included

- Product requirements and explicit non-goals
- System architecture and agent contracts
- End-to-end workflows and state machine
- API conventions and endpoint specifications
- Relational data model and migration guidance
- Synthetic data and ingestion pipeline
- Human approval and escalation policy
- Security, privacy, safety, and operational controls
- AI/LLM strategy, prompt contracts, memory policy
- Evaluation methodology, baselines, experiments, and metrics
- Testing strategy and acceptance criteria
- Deployment, observability, and incident handling
- Phased implementation roadmap and definition of done

## Project outcome

A deployed application in which an agency coordinator can simulate a caregiver cancellation, inspect an auditable multi-agent workflow, review eligible replacement candidates, approve or reject a proposed assignment, and inspect evaluation/operational metrics.

The first end-to-end vertical slice is the priority. Secondary documentation and care-note workflows must not delay a reliable shift-recovery MVP.

## Quick local setup, migrations, seeding & tests (Milestone 1)

- **LLM gateway & providers:** [`docs/LLM_PROVIDER_GUIDE.md`](docs/LLM_PROVIDER_GUIDE.md) and [`docs/FREE_TIER_LIMITATIONS.md`](docs/FREE_TIER_LIMITATIONS.md)
- **Local containers (PostgreSQL, Redis, API, Frontend):**
  ```powershell
  docker compose up -d --build
  ```
- **Install Python environment (Windows):**
  ```powershell
  python -m venv .venv
  .\.venv\Scripts\pip.exe install -e ".[dev]"
  ```
- **Run Alembic database migrations (against local `DATABASE_URL`):**
  ```powershell
  .\.venv\Scripts\alembic.exe -c backend/alembic.ini upgrade head
  ```
- **Seed deterministic synthetic data (idempotent):**
  ```powershell
  .\.venv\Scripts\python.exe -m app.simulation.seed --profile small --seed 42
  .\.venv\Scripts\python.exe -m app.simulation.seed --profile eval --seed 42
  ```
- **Bootstrap initial agency administrator (Milestone 2, reads explicit env vars):**
  ```powershell
  $env:BOOTSTRAP_ADMIN_EMAIL="admin@northstar.synthetic"
  $env:BOOTSTRAP_ADMIN_PASSWORD="<12+-char-local-password>"
  $env:BOOTSTRAP_ADMIN_NAME="Northstar Admin"
  $env:BOOTSTRAP_ADMIN_AGENCY_SLUG="northstar-home-care"
  $env:BOOTSTRAP_ADMIN_AGENCY_NAME="Northstar Home Care"
  .\.venv\Scripts\python.exe -m app.cli.bootstrap_admin
  ```
- **Run backend API locally & frontend auth shell:**
  ```powershell
  .\.venv\Scripts\uvicorn.exe app.main:app --app-dir backend --reload --port 8000
  cd frontend; npm run dev
  ```
- **Lint, typecheck, and run unit + PostgreSQL integration tests:**
  ```powershell
  .\.venv\Scripts\ruff.exe check backend
  .\.venv\Scripts\ruff.exe format --check backend
  .\.venv\Scripts\mypy.exe backend/app
  .\.venv\Scripts\pytest.exe backend/tests -v
  ```
- **Unit tests only (no PostgreSQL required):** `.\.venv\Scripts\pytest.exe backend/tests -m "not postgres" -v`
- **Scheduling Intelligence benchmarks (Greedy vs OR-Tools CP-SAT, Milestone 3 & 3.1):**
  ```powershell
  .\.venv\Scripts\python.exe -m app.evaluation.run_benchmark --profile small --seed 42 --include-stress
  .\.venv\Scripts\python.exe -m app.evaluation.run_benchmark --profile eval --seed 42 --include-stress --multi-seed 50
  ```
  See [`docs/SCHEDULING_INTELLIGENCE_SPEC.md`](docs/SCHEDULING_INTELLIGENCE_SPEC.md) for constraint formulas, objective weights, and rule definitions.
- **Frontend checks:** `cd frontend; npm run typecheck; npm run lint; npm run test; npm run build`
