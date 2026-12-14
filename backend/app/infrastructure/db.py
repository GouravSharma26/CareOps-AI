"""Database engine builder and connectivity verification for local PostgreSQL and Neon."""

import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.infrastructure.config import Settings
from app.observability.logging import redact_sensitive_text


class DatabaseHealthResult(BaseModel):
    """Safe database connectivity check result without credentials."""

    target: str
    ok: bool
    ssl_required: bool
    latency_ms: float
    database_host: str | None = None
    database_name: str | None = None
    error: str | None = None


def normalize_psycopg_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to explicitly use the SQLAlchemy psycopg 3 driver."""
    stripped = raw_url.strip()
    if stripped.startswith("postgres://"):
        return "postgresql+psycopg://" + stripped[len("postgres://") :]
    if stripped.startswith("postgresql://"):
        return "postgresql+psycopg://" + stripped[len("postgresql://") :]
    return stripped


def requires_ssl(database_url: str) -> bool:
    """Return True if URL targets Neon or explicitly requests TLS/SSL."""
    parsed = urlparse(database_url)
    host = (parsed.hostname or "").lower()
    query_params = parse_qs(parsed.query)
    sslmode = (query_params.get("sslmode") or [""])[0].lower()
    if sslmode in {"require", "verify-ca", "verify-full"}:
        return True
    return "neon.tech" in host


def build_engine(
    database_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 5,
    pool_timeout: int = 10,
    pool_recycle: int = 1800,
    connect_timeout: int = 10,
) -> Engine:
    """Create a SQLAlchemy 2 engine using psycopg 3 and conservative pooling."""
    normalized_url = normalize_psycopg_url(database_url)
    connect_args: dict[str, Any] = {"connect_timeout": connect_timeout}
    if requires_ssl(normalized_url):
        connect_args["sslmode"] = "require"

    return create_engine(
        normalized_url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_recycle=pool_recycle,
        connect_args=connect_args,
    )


def build_primary_engine(settings: Settings) -> Engine:
    """Create engine from configured primary `DATABASE_URL`."""
    return build_engine(settings.database_url.get_secret_value())


def build_neon_engine(settings: Settings) -> Engine:
    """Create engine from configured `NEON_DATABASE_URL` without altering `DATABASE_URL`."""
    if (
        settings.neon_database_url is None
        or not settings.neon_database_url.get_secret_value().strip()
    ):
        raise ValueError("NEON_DATABASE_URL is not configured")
    return build_engine(settings.neon_database_url.get_secret_value())


def check_database_connectivity(
    database_url: str,
    *,
    target_label: str = "postgres",
    engine: Engine | None = None,
) -> DatabaseHealthResult:
    """Execute a minimal read-only `SELECT 1` check and return safe metadata."""
    normalized = normalize_psycopg_url(database_url)
    parsed = urlparse(normalized)
    ssl_flag = requires_ssl(normalized)
    created_locally = engine is None
    active_engine = engine or build_engine(normalized)

    started = time.perf_counter()
    try:
        with active_engine.connect() as conn:
            result = int(conn.execute(text("SELECT 1")).scalar_one())
            if result != 1:
                raise RuntimeError(f"Unexpected SELECT 1 result: {result}")
        latency_ms = (time.perf_counter() - started) * 1000.0
        return DatabaseHealthResult(
            target=target_label,
            ok=True,
            ssl_required=ssl_flag,
            latency_ms=round(latency_ms, 2),
            database_host=parsed.hostname,
            database_name=parsed.path.lstrip("/") or None,
        )
    except (SQLAlchemyError, RuntimeError, OSError) as exc:
        latency_ms = (time.perf_counter() - started) * 1000.0
        return DatabaseHealthResult(
            target=target_label,
            ok=False,
            ssl_required=ssl_flag,
            latency_ms=round(latency_ms, 2),
            database_host=parsed.hostname,
            database_name=parsed.path.lstrip("/") or None,
            error=redact_sensitive_text(f"{type(exc).__name__}: {exc}"),
        )
    finally:
        if created_locally:
            active_engine.dispose()
