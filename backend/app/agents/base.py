"""Shared typed agent contracts, OpenTelemetry instrumentation, and canonical hashing."""

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import trace
from pydantic import BaseModel

from app.observability.logging import redact_sensitive_text, sanitize_log_fields

tracer = trace.get_tracer("careops.agents")


@dataclass(frozen=True)
class AgentContract:
    """Explicit static contract per CareOps AI agent (AGENTS.md & docs/AGENT_CATALOG.md)."""

    agent_id: str
    agent_name: str
    version: str
    purpose: str
    non_goals: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    forbidden_actions: tuple[str, ...]
    uses_llm: bool
    timeout_seconds: int = 15
    max_retries: int = 2


@dataclass(frozen=True)
class AgentExecutionMetadata:
    """Safe observable metadata recorded per agent step (no secrets or raw PII)."""

    agent_name: str
    agent_version: str
    model_provider: str
    model_name: str
    prompt_version: str
    input_hash: str
    output_payload: dict[str, Any]
    status: str
    latency_ms: float
    token_usage: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None


def compute_canonical_input_hash(payload: BaseModel | dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint of sanitized agent input."""
    raw = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    sanitized = sanitize_log_fields(raw)
    serialized = json.dumps(sanitized, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def safe_error_summary(exc: Exception) -> str:
    """Redact potential sensitive tokens from exception summaries."""
    return redact_sensitive_text(f"{type(exc).__name__}: {exc}")[:500]
