"""Structured JSON logging utilities with correlation context and secret redaction."""

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

correlation_id_ctx: ContextVar[str | None] = ContextVar("correlation_id", default=None)
request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

_REDACT_KEYS = frozenset(
    {
        "authorization",
        "password",
        "secret",
        "token",
        "api_key",
        "llm_api_key",
        "auth_secret_key",
        "database_url",
        "redis_url",
    }
)


def sanitize_log_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """Redact known sensitive keys before emitting structured logs."""
    sanitized: dict[str, Any] = {}
    for key, value in fields.items():
        if key.lower() in _REDACT_KEYS:
            sanitized[key] = "[REDACTED]"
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
            "message": record.getMessage(),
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
