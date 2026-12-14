"""Unit tests (and opt-in live tests) for local PostgreSQL and Neon connectivity."""

import os
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from app.infrastructure.config import get_settings
from app.infrastructure.db import (
    build_engine,
    check_database_connectivity,
    normalize_psycopg_url,
    requires_ssl,
)


def test_normalize_psycopg_url_and_ssl_detection() -> None:
    assert (
        normalize_psycopg_url("postgres://u:p@localhost:5432/db")
        == "postgresql+psycopg://u:p@localhost:5432/db"
    )
    assert (
        normalize_psycopg_url("postgresql://u:p@host.neon.tech/neondb?sslmode=require")
        == "postgresql+psycopg://u:p@host.neon.tech/neondb?sslmode=require"
    )
    assert requires_ssl("postgresql+psycopg://u:p@localhost:5437/careops_ai") is False
    assert requires_ssl("postgresql+psycopg://u:p@ep-test.aws.neon.tech/neondb") is True
    assert requires_ssl("postgresql+psycopg://u:p@db.internal:5432/db?sslmode=require") is True


def test_build_engine_configures_ssl_for_neon_and_conservative_pool() -> None:
    local_engine = build_engine("postgresql+psycopg://careops:dev@localhost:5437/careops_ai")
    neon_engine = build_engine("postgresql+psycopg://user:pw@ep-test.aws.neon.tech/neondb")
    try:
        assert local_engine.pool._pre_ping is True  # type: ignore[attr-defined]
        assert neon_engine.pool._pre_ping is True  # type: ignore[attr-defined]
        assert local_engine.dialect.name == "postgresql"
        assert neon_engine.dialect.name == "postgresql"
    finally:
        local_engine.dispose()
        neon_engine.dispose()


def test_check_database_connectivity_with_mock_engine() -> None:
    class _ScalarRes:
        def scalar_one(self) -> int:
            return 1

    class _MockConn:
        def execute(self, *_: Any, **__: Any) -> _ScalarRes:
            return _ScalarRes()

    class _MockEngine:
        @contextmanager
        def connect(self) -> Any:
            yield _MockConn()

        def dispose(self) -> None:
            return None

    local_res = check_database_connectivity(
        "postgresql+psycopg://careops:supersecret@localhost:5437/careops_ai",
        target_label="local_postgres",
        engine=_MockEngine(),  # type: ignore[arg-type]
    )
    assert local_res.ok is True
    assert local_res.ssl_required is False
    assert local_res.database_host == "localhost"

    neon_res = check_database_connectivity(
        "postgresql+psycopg://user:neonsecret@ep-demo.aws.neon.tech/neondb?sslmode=require",
        target_label="neon_postgres",
        engine=_MockEngine(),  # type: ignore[arg-type]
    )
    assert neon_res.ok is True
    assert neon_res.ssl_required is True
    assert neon_res.database_host == "ep-demo.aws.neon.tech"


def test_check_database_connectivity_redacts_password_on_error() -> None:
    class _FailEngine:
        def connect(self) -> Any:
            raise OperationalError(
                "SELECT 1",
                {},
                Exception("failed postgresql+psycopg://user:topsecretpw@ep-demo.neon.tech/db"),
            )

        def dispose(self) -> None:
            return None

    res = check_database_connectivity(
        "postgresql+psycopg://user:topsecretpw@ep-demo.neon.tech/db",
        target_label="neon_postgres",
        engine=_FailEngine(),  # type: ignore[arg-type]
    )
    assert res.ok is False
    assert res.error is not None
    assert "topsecretpw" not in res.error
    assert "[REDACTED]" in res.error


@pytest.mark.skipif(
    os.getenv("CAREOPS_RUN_LIVE_TESTS") != "1",
    reason="Opt-in live DB check only (set CAREOPS_RUN_LIVE_TESTS=1)",
)
def test_live_local_and_neon_connectivity() -> None:
    settings = get_settings()
    local_res = check_database_connectivity(
        settings.database_url.get_secret_value(),
        target_label="local_postgres",
    )
    assert local_res.ok is True

    assert settings.neon_database_url is not None
    neon_res = check_database_connectivity(
        settings.neon_database_url.get_secret_value(),
        target_label="neon_postgres",
    )
    assert neon_res.ok is True
    assert neon_res.ssl_required is True
