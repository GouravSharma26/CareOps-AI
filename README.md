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

## Quick local verification (Milestone 0.5)

- **LLM gateway & providers:** [`docs/LLM_PROVIDER_GUIDE.md`](docs/LLM_PROVIDER_GUIDE.md) and [`docs/FREE_TIER_LIMITATIONS.md`](docs/FREE_TIER_LIMITATIONS.md)
- **Backend checks (offline CI mode):** `.\.venv\Scripts\ruff.exe check backend`, `.\.venv\Scripts\mypy.exe backend/app`, `.\.venv\Scripts\pytest.exe backend/tests -v`
- **Local containers:** `docker compose up -d --build` (uses local `.env` overrides; keep `.env` untracked)
