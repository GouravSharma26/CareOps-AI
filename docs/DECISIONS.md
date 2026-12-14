# Architecture Decision Records (ADR) Index

Record significant decisions here. Each ADR should include: context, options, decision, rationale, consequences, status, date, and approver if human approval was required.

## ADR-001 — Modular monolith first
**Decision:** Start as a modular monolith with separately runnable API/workers.
**Reason:** Faster iteration and simpler local development while preserving boundaries.
**Revisit when:** Measured scaling or ownership requirements justify service separation.

## ADR-002 — LLMs do not commit authoritative operational state
**Decision:** LLMs may propose and interpret; domain services validate and commit.
**Reason:** Reliability, auditability, and prevention of unsafe side effects.

## ADR-003 — Human approval before assignment
**Decision:** Every assignment requires coordinator approval in MVP.
**Reason:** Consequential operational action and project safety boundary.

## ADR-004 — Synthetic data by default
**Decision:** Use generated synthetic agencies, caregivers, clients, and shifts.
**Reason:** Avoid privacy and compliance risk.

## ADR-005 — OR-Tools for scheduling
**Decision:** Use a deterministic optimization solver for hard/soft scheduling constraints.
**Reason:** LLMs are not reliable constraint solvers and results must be reproducible.

## ADR-006 — LangGraph for stateful orchestration
**Decision:** Use LangGraph unless a human-approved architecture review changes it.
**Reason:** Graph state, conditional routing, persistence, and interrupt/resume support.

## ADR-007 — Milestone 0 Python/Node tooling, quality stack, and local LLM default
**Context:** Milestone 0 requires confirming Python/Node versions, package tooling, lint/format/typecheck/test setup, and safe defaults on a Windows development environment (`Python 3.12.6`, `Node v24.13.0`, `npm 11.6.2`; `uv`/`poetry` not installed).
**Options:**
1. Standard `python -m venv .venv` + `pip` with PEP 621 `pyproject.toml`, `ruff`, `mypy` (strict + Pydantic plugin), `pytest`; frontend `npm` + `vite` + `react` + `typescript` + `eslint` + `vitest`.
2. Require installing `uv` or `poetry` globally first.
**Decision:** Use PEP 621 `pyproject.toml` with `.venv`/`pip`, `ruff`, `mypy`, and `pytest` for backend; `npm`, `vite`, `typescript`, `eslint`, and `vitest` for frontend; default `LLM_PROVIDER=fake` and `SIMULATOR_MODE=true`.
**Rationale:** Zero extra global package-manager prerequisite, standard CI reproducibility (`pip install -e ".[dev]"` and `npm ci`), strict static checks, and zero paid-LLM or external-messaging risk in local development.
**Consequences:** Developers activate `.venv` locally; `.github/workflows/ci.yml` can mirror local commands directly; live LLM providers require explicit human approval before configuration.
**Status:** Accepted (Milestone 0 safe default)
**Date:** 2026-12-14

Add future ADRs; do not silently change these decisions.
