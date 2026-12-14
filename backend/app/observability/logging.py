"""Structured JSON logging utilities with correlation context and secret redaction."""

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

correlation_id_ctx: ContextVar[str | None] = ContextVar("correlation_id", default=None)
request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

_REDACT_EXACT_KEYS = frozenset(
    {
        "authorization",
        "password",
        "secret",
        "token",
        "api_key",
        "llm_api_key",
        "gemini_api_key",
        "groq_api_key",
        "auth_secret_key",
        "database_url",
        "neon_database_url",
        "redis_url",
    }
)

_SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "secret",
    "token",
    "api_key",
    "credential",
    "database_url",
    "dsn",
)

_URL_CREDENTIALS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:\s/@]+:)([^@\s/]+)(@)")
_KEY_PREFIX_RE = re.compile(r"\b(AIza[0-9A-Za-z_-]{10,}|gsk_[0-9A-Za-z]{10,})\b")


def redact_sensitive_text(text: str) -> str:
    """Scrub embedded URL passwords and known API key patterns from text."""
    scrubbed = _URL_CREDENTIALS_RE.sub(r"\1[REDACTED]\3", text)
    scrubbed = _KEY_PREFIX_RE.sub("[REDACTED_KEY]", scrubbed)
    return scrubbed


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    if lowered in _REDACT_EXACT_KEYS:
        return True
    return any(fragment in lowered for fragment in _SENSITIVE_KEY_FRAGMENTS)


def sanitize_log_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """Redact known sensitive keys and embedded secret patterns before emitting logs."""
    sanitized: dict[str, Any] = {}
    for key, value in fields.items():
        if _is_sensitive_key(key):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = sanitize_log_fields(value)
        elif isinstance(value, str):
            sanitized[key] = redact_sensitive_text(value)
        else:
            sanitized[key] = value
    return sanitized


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line JSON with safe operational metadata."""

    def __init__(self, service_name: str, environment: str) -> None:
        super().__init__()
        self._service_name = service_name
        self._environment = environment

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "severity": record.levelname,
            "service": self._service_name,
            "environment": self._environment,
            "logger": record.name,
            "message": redact_sensitive_text(record.getMessage()),
            "request_id": request_id_ctx.get(),
            "correlation_id": correlation_id_ctx.get(),
        }
        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(sanitize_log_fields(extra_fields))
        return json.dumps(payload, default=str)


def configure_logging(service_name: str = "careops-api", environment: str = "local") -> None:
    """Configure root logger with structured JSON formatting."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter(service_name=service_name, environment=environment))
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO)
