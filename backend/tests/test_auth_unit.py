"""Unit tests for Milestone 2 security primitives, rate limiting, CLI validation, and OpenAPI."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from app.cli.bootstrap_admin import bootstrap_admin_from_env
from app.infrastructure.config import Settings
from app.infrastructure.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.main import create_app
from app.services.errors import UnauthorizedError
from app.services.rate_limit import SlidingWindowRateLimiter


def test_argon2id_hash_and_verify() -> None:
    hashed = hash_password("SyntheticAdminPass123!")
    assert hashed.startswith("$argon2id$")
    assert verify_password("SyntheticAdminPass123!", hashed) is True
    assert verify_password("WrongPassword123!", hashed) is False
    assert verify_password("anything", "not-a-valid-argon2-hash") is False


def test_jwt_create_decode_expired_and_tampered() -> None:
    settings = Settings(
        app_env="test",
        auth_secret_key="test-signing-key-with-sufficient-entropy-for-hs256",  # type: ignore[arg-type]  # noqa: S106
        auth_access_token_expire_minutes=15,
    )
    user_id = uuid4()
    agency_id = uuid4()
    token, expires_at = create_access_token(
        user_id=user_id,
        agency_id=agency_id,
        role="coordinator",
        token_jti="jti-test-1",  # noqa: S106
        settings=settings,
    )
    assert expires_at > datetime.now(UTC)

    claims = decode_access_token(token, settings=settings)
    assert claims["sub"] == str(user_id)
    assert claims["agency_id"] == str(agency_id)
    assert claims["role"] == "coordinator"
    assert claims["jti"] == "jti-test-1"

    other_settings = Settings(
        app_env="test",
        auth_secret_key="completely-different-secret-key-at-least-32-chars",  # type: ignore[arg-type]  # noqa: S106
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(token, settings=other_settings)

    with pytest.raises(UnauthorizedError):
        decode_access_token("not.a.jwt", settings=settings)

    expired_token = jwt.encode(
        {
            "sub": str(user_id),
            "agency_id": str(agency_id),
            "role": "coordinator",
            "jti": "expired-jti",
            "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
        },
        settings.auth_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError, match="expired"):
        decode_access_token(expired_token, settings=settings)


def test_sliding_window_rate_limiter() -> None:
    limiter = SlidingWindowRateLimiter()
    key = "login:127.0.0.1:op@northstar.synthetic"
    assert limiter.check_and_record(key=key, max_attempts=2, window_seconds=60) is True
    assert limiter.check_and_record(key=key, max_attempts=2, window_seconds=60) is True
    assert limiter.check_and_record(key=key, max_attempts=2, window_seconds=60) is False
    limiter.reset()
    assert limiter.check_and_record(key=key, max_attempts=2, window_seconds=60) is True


def test_bootstrap_admin_requires_explicit_strong_env_vars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BOOTSTRAP_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("BOOTSTRAP_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("BOOTSTRAP_ADMIN_AGENCY_SLUG", raising=False)

    with pytest.raises(ValueError, match="BOOTSTRAP_ADMIN_EMAIL"):
        bootstrap_admin_from_env()

    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin@northstar.synthetic")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "short")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_SLUG", "northstar-home-care")
    with pytest.raises(ValueError, match="at least 12"):
        bootstrap_admin_from_env()


def test_openapi_documents_all_milestone_2_routes() -> None:
    app = create_app(Settings(app_env="test"))
    client = TestClient(app)
    resp = client.get("/api/v1/openapi.json")
    assert resp.status_code == 200
    paths = set(resp.json()["paths"].keys())

    expected_paths = {
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/users",
        "/api/v1/users/{user_id}",
        "/api/v1/agencies/me",
        "/api/v1/agencies/me/summary",
        "/api/v1/clients",
        "/api/v1/clients/{client_id}",
        "/api/v1/caregivers",
        "/api/v1/caregivers/{caregiver_id}",
        "/api/v1/skills",
        "/api/v1/caregivers/{caregiver_id}/credentials",
        "/api/v1/caregivers/{caregiver_id}/availability",
        "/api/v1/availability/{availability_id}",
        "/api/v1/shifts",
        "/api/v1/shifts/{shift_id}",
        "/api/v1/shifts/{shift_id}/assignments",
        "/api/v1/shifts/{shift_id}/cancel",
        "/api/v1/shifts/{shift_id}/archive",
        "/api/v1/shifts/{shift_id}/events",
        "/api/v1/events/{event_id}",
    }
    missing = expected_paths - paths
    assert not missing, f"Missing OpenAPI routes: {sorted(missing)}"
