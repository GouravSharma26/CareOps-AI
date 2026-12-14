"""Database engine builder, session pooling, and connectivity checks for PostgreSQL and Neon."""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Lock
from typing import Any
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.infrastructure.config import Settings, get_settings
from app.observability.logging import redact_sensitive_text

_engine_lock = Lock()
_engine_cache: dict[str, Engine] = {}
_session_factory_cache: dict[str, sessionmaker[Session]] = {}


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


def get_cached_engine(settings: Settings | None = None) -> Engine:
    """Return a shared, pooled SQLAlchemy engine for the configured primary database."""
    resolved = settings or get_settings()
    normalized = normalize_psycopg_url(resolved.database_url.get_secret_value())
    with _engine_lock:
        engine = _engine_cache.get(normalized)
        if engine is None:
            engine = build_engine(normalized)
            _engine_cache[normalized] = engine
        return engine


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy 2 `sessionmaker` bound to `engine`."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    """Return a cached `sessionmaker` reusing the pooled primary engine."""
    resolved = settings or get_settings()
    normalized = normalize_psycopg_url(resolved.database_url.get_secret_value())
    with _engine_lock:
        factory = _session_factory_cache.get(normalized)
        if factory is None:
            engine = _engine_cache.get(normalized)
            if engine is None:
                engine = build_engine(normalized)
                _engine_cache[normalized] = engine
            factory = build_session_factory(engine)
            _session_factory_cache[normalized] = factory
        return factory


def dispose_cached_engines() -> None:
    """Dispose all cached engines (for graceful shutdown or test cleanup)."""
    with _engine_lock:
        for engine in _engine_cache.values():
            engine.dispose()
        _engine_cache.clear()
        _session_factory_cache.clear()


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Provide a transactional SQLAlchemy session scope with automatic rollback/close."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db_session(settings: Settings | None = None) -> Iterator[Session]:
    """Yield a pooled database session and guarantee clean rollback/close."""
    factory = get_session_factory(settings)
    session = factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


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
