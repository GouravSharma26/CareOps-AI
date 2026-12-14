"""Unit tests for Milestone 2 & 2.1 security primitives, rate limiting, cookies, and OpenAPI."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from app.cli.bootstrap_admin import bootstrap_admin_from_env
from app.infrastructure.config import Settings
from app.infrastructure.security import (
    create_access_token,
    create_csrf_token,
    decode_access_token,
    hash_password,
    verify_csrf_token,
    verify_password,
)
from app.main import create_app
from app.services.auth_service import AuthService
from app.services.errors import RateLimitedError, UnauthorizedError
from app.services.rate_limit import SlidingWindowRateLimiter, extract_client_ip


def test_argon2id_hash_and_verify() -> None:
    hashed = hash_password("SyntheticAdminPass123!")
    assert hashed.startswith("$argon2id$")
    assert verify_password("SyntheticAdminPass123!", hashed) is True
    assert verify_password("WrongPassword123!", hashed) is False
    assert verify_password("anything", "not-a-valid-argon2-hash") is False


def test_jwt_create_decode_expired_tampered_and_iss_aud() -> None:
    settings = Settings(
        app_env="test",
        auth_secret_key="test-signing-key-with-sufficient-entropy-for-hs256",  # type: ignore[arg-type]  # noqa: S106
        auth_access_token_expire_minutes=15,
        auth_jwt_issuer="careops-test-iss",
        auth_jwt_audience="careops-test-aud",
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
    assert claims["iss"] == "careops-test-iss"
    assert claims["aud"] == "careops-test-aud"

    wrong_issuer = Settings(
        app_env="test",
        auth_secret_key=settings.auth_secret_key,
        auth_jwt_issuer="different-issuer",
        auth_jwt_audience="careops-test-aud",
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(token, settings=wrong_issuer)

    wrong_audience = Settings(
        app_env="test",
        auth_secret_key=settings.auth_secret_key,
        auth_jwt_issuer="careops-test-iss",
        auth_jwt_audience="different-audience",
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(token, settings=wrong_audience)

    # Missing iss/aud claims must be rejected
    no_iss_aud = jwt.encode(
        {
            "sub": str(user_id),
            "agency_id": str(agency_id),
            "role": "coordinator",
            "jti": "jti-no-iss-aud",
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(minutes=10)).timestamp()),
        },
        settings.auth_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(no_iss_aud, settings=settings)

    other_settings = Settings(
        app_env="test",
        auth_secret_key="completely-different-secret-key-at-least-32-chars",  # type: ignore[arg-type]  # noqa: S106
        auth_jwt_issuer="careops-test-iss",
        auth_jwt_audience="careops-test-aud",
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
            "iss": "careops-test-iss",
            "aud": "careops-test-aud",
            "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
        },
        settings.auth_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError, match="expired"):
        decode_access_token(expired_token, settings=settings)


def test_csrf_token_and_production_cookie_config_enforcement() -> None:
    settings = Settings(
        app_env="production",
        auth_secret_key="production-entropy-secret-key-at-least-32-chars",  # type: ignore[arg-type]  # noqa: S106
        database_url="postgresql+psycopg://user:strong@db.example.com/careops",  # type: ignore[arg-type]
        cors_origins="https://careops-ai.pages.dev",
    )
    assert settings.resolved_cookie_secure is True
    assert settings.resolved_cookie_samesite == "none"

    csrf = create_csrf_token(token_jti="jti-csrf-1", settings=settings)  # noqa: S106
    assert (
        verify_csrf_token(
            header_token=csrf,
            cookie_token=csrf,
            token_jti="jti-csrf-1",  # noqa: S106
            settings=settings,
        )
        is True
    )
    assert (
        verify_csrf_token(
            header_token="tampered",  # noqa: S106
            cookie_token=csrf,
            token_jti="jti-csrf-1",  # noqa: S106
            settings=settings,
        )
        is False
    )
    assert (
        verify_csrf_token(
            header_token=csrf,
            cookie_token=csrf,
            token_jti="different-session",  # noqa: S106
            settings=settings,
        )
        is False
    )

    with pytest.raises(ValueError, match="AUTH_COOKIE_SECURE"):
        Settings(
            app_env="production",
            auth_secret_key="production-entropy-secret-key-at-least-32-chars",  # type: ignore[arg-type]  # noqa: S106
            database_url="postgresql+psycopg://user:strong@db.example.com/careops",  # type: ignore[arg-type]
            cors_origins="https://careops-ai.pages.dev",
            auth_cookie_secure=False,
        )

    with pytest.raises(ValueError, match="https://"):
        Settings(
            app_env="production",
            auth_secret_key="production-entropy-secret-key-at-least-32-chars",  # type: ignore[arg-type]  # noqa: S106
            database_url="postgresql+psycopg://user:strong@db.example.com/careops",  # type: ignore[arg-type]
            cors_origins="http://careops-ai.pages.dev",
        )

    with pytest.raises(ValueError, match="SameSite=None"):
        Settings(
            app_env="local",
            auth_cookie_samesite="none",
            auth_cookie_secure=False,
        )


def test_missing_user_login_runs_dummy_argon2_verification_and_generic_error() -> None:
    limiter = SlidingWindowRateLimiter()
    settings = Settings(app_env="test")
    mock_session = MagicMock()
    service = AuthService(mock_session, settings, rate_limiter=limiter)
    service._users.get_by_email = MagicMock(return_value=None)  # type: ignore[method-assign]

    sample_secret = "SomeCandidatePassword123!"  # noqa: S105
    with patch("app.services.auth_service.verify_password", return_value=False) as verify_spy:
        with pytest.raises(UnauthorizedError, match=r"^Invalid email or password$"):
            service.login(
                email="nonexistent@northstar.synthetic",
                password=sample_secret,
                client_ip="127.0.0.1",
            )
        assert verify_spy.call_count == 1
        called_pw, called_hash = verify_spy.call_args[0]
        assert called_pw == sample_secret
        assert str(called_hash).startswith("$argon2id$")


def test_rate_limit_independent_ip_account_keys_and_trusted_proxy() -> None:
    settings_untrusted = Settings(
        app_env="test",
        auth_login_rate_limit_max_attempts=2,
        auth_login_rate_limit_ip_max_attempts=3,
        auth_login_rate_limit_account_max_attempts=2,
        auth_login_rate_limit_window_seconds=60,
    )
    assert (
        extract_client_ip(
            remote_host="203.0.113.9",
            x_forwarded_for="198.51.100.1",
            settings=settings_untrusted,
        )
        == "203.0.113.9"
    )

    settings_trusted = Settings(
        app_env="test",
        trusted_proxy_ips="10.0.0.0/8",
    )
    assert (
        extract_client_ip(
            remote_host="10.1.2.3",
            x_forwarded_for="1.1.1.1, 198.51.100.77, 10.9.8.7",
            settings=settings_trusted,
        )
        == "198.51.100.77"
    )

    # Separate IP bucket blocks rotating accounts from same IP
    limiter = SlidingWindowRateLimiter()
    mock_session = MagicMock()
    service = AuthService(mock_session, settings_untrusted, rate_limiter=limiter)
    service._users.get_by_email = MagicMock(return_value=None)  # type: ignore[method-assign]

    bad_secret = "WrongPassword123!"  # noqa: S105
    for idx in range(3):
        with pytest.raises(UnauthorizedError):
            service.login(
                email=f"u{idx}@northstar.synthetic",
                password=bad_secret,
                client_ip="198.51.100.10",
            )
    with pytest.raises(RateLimitedError):
        service.login(
            email="u99@northstar.synthetic",
            password=bad_secret,
            client_ip="198.51.100.10",
        )

    # Separate account bucket blocks rotating IPs targeting same account
    limiter.reset()
    for idx in range(2):
        with pytest.raises(UnauthorizedError):
            service.login(
                email="victim@northstar.synthetic",
                password=bad_secret,
                client_ip=f"198.51.100.{20 + idx}",
            )
    with pytest.raises(RateLimitedError):
        service.login(
            email="victim@northstar.synthetic",
            password=bad_secret,
            client_ip="198.51.100.99",
        )


def test_sliding_window_rate_limiter() -> None:
    limiter = SlidingWindowRateLimiter()
    key = "login:127.0.0.1:op@northstar.synthetic"
    assert limiter.check_and_record(key=key, max_attempts=2, window_seconds=60) is True
    assert limiter.check_and_record(key=key, max_attempts=2, window_seconds=60) is True
    assert limiter.check_and_record(key=key, max_attempts=2, window_seconds=60) is False
    limiter.reset()
    assert limiter.check_and_record(key=key, max_attempts=2, window_seconds=60) is True


def test_rate_limiter_expired_key_cleanup_and_memory_bounds() -> None:
    current_time = [100.0]
    limiter = SlidingWindowRateLimiter(time_fn=lambda: current_time[0], max_keys=3)

    assert limiter.check_and_record(key="k1", max_attempts=2, window_seconds=10) is True
    current_time[0] = 105.0
    assert limiter.check_and_record(key="k2", max_attempts=2, window_seconds=10) is True
    assert limiter.check_and_record(key="k3", max_attempts=2, window_seconds=10) is True
    assert limiter.active_key_count == 3

    # Adding a 4th active key enforces max_keys LRU cap (evicts k1)
    assert limiter.check_and_record(key="k4", max_attempts=2, window_seconds=10) is True
    assert limiter.active_key_count == 3

    # Advancing time past window cleans up all expired buckets
    current_time[0] = 120.0
    evicted = limiter.prune_expired()
    assert evicted == 3
    assert limiter.active_key_count == 0


def test_trusted_proxy_cidr_validation_multihop_and_spoofing() -> None:
    with pytest.raises(ValueError):
        Settings(app_env="test", trusted_proxy_ips="not-a-valid-cidr")

    settings_multihop = Settings(
        app_env="test",
        trusted_proxy_ips="10.0.0.0/8, 172.16.0.0/12",
    )
    # Multi-hop proxies: rightmost non-trusted IP is real client; attacker-prepended 1.1.1.1 ignored
    assert (
        extract_client_ip(
            remote_host="10.1.2.3",
            x_forwarded_for="1.1.1.1, 203.0.113.55, 172.16.4.1, 10.9.8.7",
            settings=settings_multihop,
        )
        == "203.0.113.55"
    )
    # Untrusted peer cannot spoof X-Forwarded-For even if trusted CIDR list is configured
    assert (
        extract_client_ip(
            remote_host="198.51.100.8",
            x_forwarded_for="203.0.113.55",
            settings=settings_multihop,
        )
        == "198.51.100.8"
    )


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
