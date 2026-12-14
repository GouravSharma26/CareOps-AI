"""PostgreSQL-backed FastAPI integration tests for Milestone 2 operational APIs."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from urllib.parse import urlparse, urlunparse
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cli.bootstrap_admin import bootstrap_admin_from_env
from app.infrastructure.config import Settings, get_settings
from app.infrastructure.db import (
    build_engine,
    build_session_factory,
    dispose_cached_engines,
    normalize_psycopg_url,
    requires_ssl,
    session_scope,
)
from app.main import create_app
from app.models.agency import Agency
from app.models.idempotency import IdempotencyRecord
from app.models.shift import Shift, ShiftAssignment
from app.models.shift_event import ShiftEvent
from app.models.user import User
from app.repositories.agency_repository import AgencyRepository
from app.services.cancellation_service import CancellationService
from app.services.errors import ConflictError
from app.services.rate_limit import get_login_rate_limiter

pytestmark = pytest.mark.postgres

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ALEMBIC_INI = _REPO_ROOT / "backend" / "alembic.ini"
_API_TEST_DB = "careops_ai_api_test"
_TEST_JWT_SECRET = "test-only-api-integration-secret-key-32chars"  # noqa: S105


def _resolve_api_test_db_urls() -> tuple[str, str]:
    raw_url = os.getenv("TEST_DATABASE_URL") or get_settings().database_url.get_secret_value()
    normalized = normalize_psycopg_url(raw_url)
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").lower()
    if requires_ssl(normalized) or "neon.tech" in host:
        pytest.skip("Refusing to run destructive test DB recreation against Neon/SSL database")
    if host not in {"localhost", "127.0.0.1", "postgres"}:
        pytest.skip(f"Refusing to run destructive test DB recreation on non-local host '{host}'")

    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_db_url = urlunparse(parsed._replace(path=f"/{_API_TEST_DB}"))
    return admin_url, test_db_url


@pytest.fixture(scope="module")
def api_test_env() -> Iterator[tuple[Engine, Settings, TestClient]]:
    """Create a dedicated empty `careops_ai_api_test` DB, migrate to head, and yield TestClient."""
    admin_url, test_db_url = _resolve_api_test_db_urls()
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": _API_TEST_DB},
            )
            conn.execute(text("DROP DATABASE IF EXISTS careops_ai_api_test"))
            conn.execute(text("CREATE DATABASE careops_ai_api_test"))
    except Exception as exc:
        admin_engine.dispose()
        pytest.skip(f"Local PostgreSQL unavailable for API integration tests: {type(exc).__name__}")

    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", test_db_url)
    command.upgrade(cfg, "head")

    dispose_cached_engines()
    get_login_rate_limiter().reset()

    test_settings = Settings(
        app_env="test",
        database_url=SecretStr(test_db_url),
        auth_secret_key=SecretStr(_TEST_JWT_SECRET),
        auth_access_token_expire_minutes=30,
        auth_login_rate_limit_max_attempts=5,
        auth_login_rate_limit_window_seconds=60,
    )
    engine = build_engine(test_db_url)
    app = create_app(test_settings)
    client = TestClient(app)
    try:
        yield engine, test_settings, client
    finally:
        client.close()
        dispose_cached_engines()
        engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": _API_TEST_DB},
            )
            conn.execute(text("DROP DATABASE IF EXISTS careops_ai_api_test"))
        admin_engine.dispose()


def _login_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password, "delivery_mode": "bearer"},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    assert token
    return {"Authorization": f"Bearer {token}"}


def test_01_bootstrap_admin_and_auth_session_lifecycle(
    api_test_env: tuple[Engine, Settings, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, settings, client = api_test_env
    db_url = settings.database_url.get_secret_value()

    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin.a@northstar.synthetic")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "NorthstarAdminPass#2026")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_NAME", "Agency Admin A")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_SLUG", "northstar-home-care")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_NAME", "Northstar Home Care")

    first = bootstrap_admin_from_env(database_url=db_url)
    assert first["status"] == "created"
    second = bootstrap_admin_from_env(database_url=db_url)
    assert second["status"] == "already_exists"
    assert second["user_id"] == first["user_id"]

    # Password stored as Argon2id hash, never plaintext
    with Session(engine) as session:
        user_row = session.scalar(select(User).where(User.email == "admin.a@northstar.synthetic"))
        assert user_row is not None
        assert user_row.password_hash.startswith("$argon2id$")
        assert "NorthstarAdminPass" not in user_row.password_hash

    # Unauthenticated request -> 401 with no-store cache headers
    unauth_me = client.get("/api/v1/auth/me")
    assert unauth_me.status_code == 401
    assert unauth_me.json()["error"]["code"] == "UNAUTHORIZED"
    assert "no-store" in unauth_me.headers.get("cache-control", "")

    # Malformed token -> 401
    bad_me = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt.value"})
    assert bad_me.status_code == 401

    # Browser login (default delivery_mode="cookie") must NOT return access_token in JSON
    browser_login = client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://localhost:5173"},
        json={"email": "admin.a@northstar.synthetic", "password": "NorthstarAdminPass#2026"},
    )
    assert browser_login.status_code == 200
    assert "access_token" not in browser_login.json()
    assert "no-store" in browser_login.headers.get("cache-control", "")

    # Even if delivery_mode="bearer" is sent alongside an Origin header, raw JWT is suppressed
    origin_bearer_attempt = client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://localhost:5173"},
        json={
            "email": "admin.a@northstar.synthetic",
            "password": "NorthstarAdminPass#2026",
            "delivery_mode": "bearer",
        },
    )
    assert origin_bearer_attempt.status_code == 200
    assert "access_token" not in origin_bearer_attempt.json()

    # Non-browser explicit Bearer login -> 200 + access_token + no-store headers
    login_resp = client.post(
        "/api/v1/auth/login",
        json={
            "email": "admin.a@northstar.synthetic",
            "password": "NorthstarAdminPass#2026",
            "delivery_mode": "bearer",
        },
    )
    assert login_resp.status_code == 200
    assert "no-store" in login_resp.headers.get("cache-control", "")
    assert login_resp.headers.get("pragma") == "no-cache"
    body = login_resp.json()
    assert body["user"]["role"] == "admin"
    assert body["user"]["agency_name"] == "Northstar Home Care"
    assert "password_hash" not in body["user"]

    headers = {"Authorization": f"Bearer {body['access_token']}"}
    me_resp = client.get("/api/v1/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert "no-store" in me_resp.headers.get("cache-control", "")
    assert me_resp.json()["email"] == "admin.a@northstar.synthetic"

    # Logout revokes session -> subsequent /auth/me fails 401
    logout_resp = client.post("/api/v1/auth/logout", headers=headers)
    assert logout_resp.status_code == 200
    assert "no-store" in logout_resp.headers.get("cache-control", "")
    assert logout_resp.json()["revoked"] is True

    revoked_me = client.get("/api/v1/auth/me", headers=headers)
    assert revoked_me.status_code == 401


def test_02_login_rate_limiting_and_user_deactivation(
    api_test_env: tuple[Engine, Settings, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, settings, client = api_test_env
    get_login_rate_limiter().reset()

    # Create a second agency + admin via bootstrap CLI for cross-tenant isolation tests
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin.b@harbor.synthetic")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "HarborAdminPass#2026")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_NAME", "Agency Admin B")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_SLUG", "harbor-care")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_NAME", "Harbor Care Services")
    bootstrap_admin_from_env(database_url=settings.database_url.get_secret_value())

    admin_a_headers = _login_headers(
        client, "admin.a@northstar.synthetic", "NorthstarAdminPass#2026"
    )

    # Provision coordinator and researcher in Agency A
    coord_resp = client.post(
        "/api/v1/users",
        headers=admin_a_headers,
        json={
            "email": "coord.a@northstar.synthetic",
            "display_name": "Coordinator A",
            "role": "coordinator",
            "password": "CoordinatorPass#2026",
        },
    )
    assert coord_resp.status_code == 201
    coord_user = coord_resp.json()

    res_resp = client.post(
        "/api/v1/users",
        headers=admin_a_headers,
        json={
            "email": "researcher.a@northstar.synthetic",
            "display_name": "Researcher A",
            "role": "researcher",
            "password": "ResearcherPass#2026",
        },
    )
    assert res_resp.status_code == 201
    res_user = res_resp.json()

    # Coordinator cannot manage users or patch agency settings -> 403
    coord_headers = _login_headers(client, "coord.a@northstar.synthetic", "CoordinatorPass#2026")
    assert client.get("/api/v1/users", headers=coord_headers).status_code == 403
    assert (
        client.patch(
            "/api/v1/agencies/me", headers=coord_headers, json={"name": "Unauthorized"}
        ).status_code
        == 403
    )

    # Admin updates Agency A name & checks summary
    patch_agency = client.patch(
        "/api/v1/agencies/me",
        headers=admin_a_headers,
        json={"timezone": "America/Chicago"},
    )
    assert patch_agency.status_code == 200
    assert patch_agency.json()["timezone"] == "America/Chicago"

    # Login researcher, then deactivate researcher -> active session revoked immediately -> 401
    res_headers = _login_headers(client, "researcher.a@northstar.synthetic", "ResearcherPass#2026")
    assert client.get("/api/v1/auth/me", headers=res_headers).status_code == 200

    # Stale version conflict -> 409
    stale_patch = client.patch(
        f"/api/v1/users/{res_user['id']}",
        headers=admin_a_headers,
        json={"status": "inactive", "version": 99},
    )
    assert stale_patch.status_code == 409

    deactivate = client.patch(
        f"/api/v1/users/{res_user['id']}",
        headers=admin_a_headers,
        json={"status": "inactive", "version": res_user["version"]},
    )
    assert deactivate.status_code == 200
    assert deactivate.json()["status"] == "inactive"
    assert deactivate.json()["version"] == 2
    assert client.get("/api/v1/auth/me", headers=res_headers).status_code == 401

    # Re-activate researcher for RBAC read-only tests later
    reactivate = client.patch(
        f"/api/v1/users/{res_user['id']}",
        headers=admin_a_headers,
        json={"status": "active", "version": 2},
    )
    assert reactivate.status_code == 200

    # Rate limit after 5 bad attempts on same ip+email -> 429
    for _ in range(5):
        bad = client.post(
            "/api/v1/auth/login",
            json={"email": "ratelimit.target@northstar.synthetic", "password": "wrong"},
        )
        assert bad.status_code == 401
    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "ratelimit.target@northstar.synthetic", "password": "wrong"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    get_login_rate_limiter().reset()
    assert coord_user["agency_id"] != ""


def test_03_operational_crud_rbac_cross_agency_isolation_and_optimistic_concurrency(
    api_test_env: tuple[Engine, Settings, TestClient],
) -> None:
    _engine, _settings, client = api_test_env
    coord_a = _login_headers(client, "coord.a@northstar.synthetic", "CoordinatorPass#2026")
    res_a = _login_headers(client, "researcher.a@northstar.synthetic", "ResearcherPass#2026")
    admin_b = _login_headers(client, "admin.b@harbor.synthetic", "HarborAdminPass#2026")

    # Researcher can read but gets 403 on mutations
    assert client.get("/api/v1/clients", headers=res_a).status_code == 200
    assert (
        client.post(
            "/api/v1/clients",
            headers=res_a,
            json={
                "synthetic_code": "CL-FORBIDDEN",
                "display_name": "Blocked",
                "service_region": "North",
                "service_address_synthetic": "100 Main St",
            },
        ).status_code
        == 403
    )

    # Create client in Agency A (forged agency_id in body is ignored by schema / JWT wins)
    agency_b_id = client.get("/api/v1/agencies/me", headers=admin_b).json()["id"]
    c_resp = client.post(
        "/api/v1/clients",
        headers=coord_a,
        json={
            "agency_id": agency_b_id,
            "synthetic_code": "CL-A-001",
            "display_name": "Client Alpha",
            "service_region": "North",
            "service_address_synthetic": "100 Synthetic Maple Ave",
        },
    )
    assert c_resp.status_code == 201
    client_a = c_resp.json()
    assert client_a["agency_id"] != agency_b_id

    # Patch & filter client
    c_patch = client.patch(
        f"/api/v1/clients/{client_a['id']}",
        headers=coord_a,
        json={"service_region": "Central"},
    )
    assert c_patch.status_code == 200
    assert c_patch.json()["service_region"] == "Central"

    c_list = client.get("/api/v1/clients?service_region=Central&search=Alpha", headers=coord_a)
    assert c_list.status_code == 200
    assert c_list.json()["pagination"]["total"] == 1

    # Cross-agency access returns 404 (never leaks existence)
    assert client.get(f"/api/v1/clients/{client_a['id']}", headers=admin_b).status_code == 404
    assert (
        client.patch(
            f"/api/v1/clients/{client_a['id']}", headers=admin_b, json={"status": "inactive"}
        ).status_code
        == 404
    )

    # Caregiver + Skill + Credential + Availability CRUD
    cg_resp = client.post(
        "/api/v1/caregivers",
        headers=coord_a,
        json={
            "synthetic_code": "CG-A-001",
            "display_name": "Caregiver Alpha",
            "synthetic_phone": "555-010-1000",
            "home_region": "Central",
        },
    )
    assert cg_resp.status_code == 201
    cg = cg_resp.json()
    assert cg["version"] == 1

    # Optimistic concurrency on Caregiver PATCH
    cg_patch = client.patch(
        f"/api/v1/caregivers/{cg['id']}",
        headers=coord_a,
        json={"version": 1, "display_name": "Caregiver Alpha Updated"},
    )
    assert cg_patch.status_code == 200
    assert cg_patch.json()["version"] == 2
    assert (
        client.patch(
            f"/api/v1/caregivers/{cg['id']}",
            headers=coord_a,
            json={"version": 1, "display_name": "Stale Update"},
        ).status_code
        == 409
    )

    # Skills
    sk_resp = client.post(
        "/api/v1/skills",
        headers=coord_a,
        json={"code": "DEMENTIA_CARE", "name": "Dementia Care"},
    )
    assert sk_resp.status_code == 201
    assert client.get("/api/v1/skills", headers=res_a).json()["pagination"]["total"] == 1

    # Credentials
    now = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    cred_resp = client.post(
        f"/api/v1/caregivers/{cg['id']}/credentials",
        headers=coord_a,
        json={
            "credential_type": "CNA_LICENSE",
            "credential_number_synthetic": "SYN-CNA-1001",
            "issued_at": (now - timedelta(days=30)).isoformat(),
            "expires_at": (now + timedelta(days=365)).isoformat(),
        },
    )
    assert cred_resp.status_code == 201
    assert (
        client.get(f"/api/v1/caregivers/{cg['id']}/credentials", headers=admin_b).status_code == 404
    )
    assert (
        client.get(f"/api/v1/caregivers/{cg['id']}/credentials", headers=res_a).json()[
            "pagination"
        ]["total"]
        == 1
    )

    # Availability
    av_resp = client.post(
        f"/api/v1/caregivers/{cg['id']}/availability",
        headers=coord_a,
        json={
            "start_at": now.isoformat(),
            "end_at": (now + timedelta(hours=8)).isoformat(),
            "availability_status": "available",
        },
    )
    assert av_resp.status_code == 201
    av = av_resp.json()
    av_patch = client.patch(
        f"/api/v1/availability/{av['id']}",
        headers=coord_a,
        json={"version": av["version"], "availability_status": "preferred"},
    )
    assert av_patch.status_code == 200
    assert av_patch.json()["version"] == 2
    assert (
        client.patch(
            f"/api/v1/availability/{av['id']}",
            headers=coord_a,
            json={"version": 1, "availability_status": "unavailable"},
        ).status_code
        == 409
    )


def test_04_shift_cancellation_idempotency_archive_and_concurrency(
    api_test_env: tuple[Engine, Settings, TestClient],
) -> None:
    engine, _settings, client = api_test_env
    coord_a = _login_headers(client, "coord.a@northstar.synthetic", "CoordinatorPass#2026")
    res_a = _login_headers(client, "researcher.a@northstar.synthetic", "ResearcherPass#2026")
    admin_b = _login_headers(client, "admin.b@harbor.synthetic", "HarborAdminPass#2026")

    client_a = client.get("/api/v1/clients", headers=coord_a).json()["items"][0]
    cg_a = client.get("/api/v1/caregivers", headers=coord_a).json()["items"][0]

    start_at = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
    end_at = datetime(2026, 12, 20, 13, 0, tzinfo=UTC)

    shift_resp = client.post(
        "/api/v1/shifts",
        headers=coord_a,
        json={
            "client_id": client_a["id"],
            "external_ref": "SHF-A-2001",
            "start_at": start_at.isoformat(),
            "end_at": end_at.isoformat(),
            "service_region": "Central",
            "status": "assigned",
            "urgency": "high",
        },
    )
    assert shift_resp.status_code == 201
    shift = shift_resp.json()

    # Attach confirmed assignment
    assign_resp = client.post(
        f"/api/v1/shifts/{shift['id']}/assignments",
        headers=coord_a,
        json={
            "caregiver_id": cg_a["id"],
            "status": "confirmed",
            "assignment_start_at": start_at.isoformat(),
            "assignment_end_at": end_at.isoformat(),
        },
    )
    assert assign_resp.status_code == 201

    # Archive blocked while active confirmed assignment exists -> 409
    assert client.post(f"/api/v1/shifts/{shift['id']}/archive", headers=coord_a).status_code == 409

    # Missing Idempotency-Key -> 400
    no_key = client.post(
        f"/api/v1/shifts/{shift['id']}/cancel",
        headers=coord_a,
        json={"caregiver_id": cg_a["id"], "reason": "illness"},
    )
    assert no_key.status_code == 400
    assert no_key.json()["error"]["code"] == "VALIDATION_ERROR"

    # Cross-agency cancel -> 404
    assert (
        client.post(
            f"/api/v1/shifts/{shift['id']}/cancel",
            headers={**admin_b, "Idempotency-Key": "cross-agency-key"},
            json={"caregiver_id": cg_a["id"], "reason": "illness"},
        ).status_code
        == 404
    )

    # Valid caregiver cancellation
    cancel_payload = {"caregiver_id": cg_a["id"], "reason": "caregiver_illness"}
    cancel_resp = client.post(
        f"/api/v1/shifts/{shift['id']}/cancel",
        headers={**coord_a, "Idempotency-Key": "cancel-key-001"},
        json=cancel_payload,
    )
    assert cancel_resp.status_code == 200
    c_body = cancel_resp.json()
    assert c_body["shift_status"] == "uncovered"
    assert c_body["shift_version"] == 2
    assert c_body["idempotent_replay"] is False
    assert c_body["event"]["event_type"] == "caregiver_cancellation"
    event_id = c_body["event"]["id"]

    # Replay exact same Idempotency-Key + payload -> 200 idempotent_replay=True, same event
    replay_resp = client.post(
        f"/api/v1/shifts/{shift['id']}/cancel",
        headers={**coord_a, "Idempotency-Key": "cancel-key-001"},
        json=cancel_payload,
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["idempotent_replay"] is True
    assert replay_resp.json()["event"]["id"] == event_id

    # Conflicting Idempotency-Key reuse with different payload -> 409 IDEMPOTENCY_CONFLICT
    conflict_resp = client.post(
        f"/api/v1/shifts/{shift['id']}/cancel",
        headers={**coord_a, "Idempotency-Key": "cancel-key-001"},
        json={"caregiver_id": cg_a["id"], "reason": "different_reason"},
    )
    assert conflict_resp.status_code == 409
    assert conflict_resp.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    # Event queries & cross-agency event isolation
    events_list = client.get(f"/api/v1/shifts/{shift['id']}/events", headers=res_a)
    assert events_list.status_code == 200
    assert events_list.json()["pagination"]["total"] == 1
    assert client.get(f"/api/v1/events/{event_id}", headers=res_a).status_code == 200
    assert client.get(f"/api/v1/events/{event_id}", headers=admin_b).status_code == 404

    # Archive now succeeds (shift has no active assignments, immutable ShiftEvent stays intact!)
    arch_resp = client.post(
        f"/api/v1/shifts/{shift['id']}/archive",
        headers=coord_a,
        json={"version": 2},
    )
    assert arch_resp.status_code == 200
    assert arch_resp.json()["status"] == "archived"
    assert client.get(f"/api/v1/events/{event_id}", headers=res_a).status_code == 200

    # Agency summary reflects live scoped counts
    summary_resp = client.get("/api/v1/agencies/me/summary", headers=res_a)
    assert summary_resp.status_code == 200
    assert summary_resp.json()["counts"] == {
        "clients": 1,
        "caregivers": 1,
        "shifts": 1,
        "events": 1,
    }

    # Concurrent idempotent cancellation test on a fresh shift against real PostgreSQL
    shift2 = client.post(
        "/api/v1/shifts",
        headers=coord_a,
        json={
            "client_id": client_a["id"],
            "external_ref": "SHF-A-2002",
            "start_at": (start_at + timedelta(days=1)).isoformat(),
            "end_at": (end_at + timedelta(days=1)).isoformat(),
            "service_region": "Central",
            "status": "assigned",
        },
    ).json()
    client.post(
        f"/api/v1/shifts/{shift2['id']}/assignments",
        headers=coord_a,
        json={
            "caregiver_id": cg_a["id"],
            "status": "confirmed",
            "assignment_start_at": (start_at + timedelta(days=1)).isoformat(),
            "assignment_end_at": (end_at + timedelta(days=1)).isoformat(),
        },
    )

    cancel_barrier = Barrier(2)

    def _fire_cancel() -> tuple[int, bool, str]:
        cancel_barrier.wait()
        resp = client.post(
            f"/api/v1/shifts/{shift2['id']}/cancel",
            headers={**coord_a, "Idempotency-Key": "concurrent-cancel-key"},
            json={"caregiver_id": cg_a["id"], "reason": "concurrent_test"},
        )
        return resp.status_code, resp.json()["idempotent_replay"], resp.json()["event"]["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        r1_fut = pool.submit(_fire_cancel)
        r2_fut = pool.submit(_fire_cancel)
        r1 = r1_fut.result()
        r2 = r2_fut.result()

    assert r1[0] == 200 and r2[0] == 200
    assert {r1[1], r2[1]} == {False, True}
    assert r1[2] == r2[2]

    # Concurrent PATCH optimistic concurrency on shift2: 1 succeeds, 1 gets 409 CONFLICT
    patch_barrier = Barrier(2)

    def _fire_patch() -> int:
        patch_barrier.wait()
        resp = client.patch(
            f"/api/v1/shifts/{shift2['id']}",
            headers=coord_a,
            json={"version": 2, "urgency": "critical"},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        pf1 = pool.submit(_fire_patch)
        pf2 = pool.submit(_fire_patch)
        p1 = pf1.result()
        p2 = pf2.result()

    assert sorted([p1, p2]) == [200, 409]

    # Rollback check: failing ShiftEvent insert rolls back shift, assignment, & idempotency
    shift3 = client.post(
        "/api/v1/shifts",
        headers=coord_a,
        json={
            "client_id": client_a["id"],
            "external_ref": "SHF-A-2003",
            "start_at": (start_at + timedelta(days=2)).isoformat(),
            "end_at": (end_at + timedelta(days=2)).isoformat(),
            "service_region": "Central",
            "status": "assigned",
        },
    ).json()
    client.post(
        f"/api/v1/shifts/{shift3['id']}/assignments",
        headers=coord_a,
        json={
            "caregiver_id": cg_a["id"],
            "status": "confirmed",
            "assignment_start_at": (start_at + timedelta(days=2)).isoformat(),
            "assignment_end_at": (end_at + timedelta(days=2)).isoformat(),
        },
    )

    factory = build_session_factory(engine)
    with session_scope(factory) as session:
        service = CancellationService(session)

        def _failing_record(*_args: object, **_kwargs: object) -> ShiftEvent:
            raise IntegrityError("simulated constraint failure", {}, Exception("boom"))

        service._events.record_event = _failing_record  # type: ignore[method-assign]
        with pytest.raises(ConflictError):
            service.cancel_shift(
                agency_id=UUID(client_a["agency_id"]),
                shift_id=UUID(shift3["id"]),
                actor_id="user:rollback-test",
                idempotency_key="rollback-key-001",
                caregiver_id=UUID(cg_a["id"]),
            )

    # Confirm nothing persisted from the rolled-back cancellation
    with Session(engine) as verify_session:
        s3 = verify_session.get(Shift, UUID(shift3["id"]))
        assert s3 is not None
        assert s3.status == "assigned"
        assert s3.version == 1
        a3 = verify_session.scalar(
            select(ShiftAssignment).where(ShiftAssignment.shift_id == UUID(shift3["id"]))
        )
        assert a3 is not None and a3.status == "confirmed"
        idem = verify_session.scalar(
            select(IdempotencyRecord).where(IdempotencyRecord.idempotency_key == "rollback-key-001")
        )
        assert idem is None
        # Ensure second agency record exists in DB
        assert len(AgencyRepository(verify_session).list_all()) == 2
        agency_obj = verify_session.get(Agency, UUID(client_a["agency_id"]))
        assert isinstance(agency_obj, Agency)


def test_05_concurrent_atomic_optimistic_concurrency_across_versioned_entities(
    api_test_env: tuple[Engine, Settings, TestClient],
) -> None:
    engine, _settings, client = api_test_env
    admin_a = _login_headers(client, "admin.a@northstar.synthetic", "NorthstarAdminPass#2026")
    coord_a = _login_headers(client, "coord.a@northstar.synthetic", "CoordinatorPass#2026")

    # 1. Concurrent Caregiver PATCH race with Barrier synchronization
    cg = client.get("/api/v1/caregivers", headers=coord_a).json()["items"][0]
    cg_version = cg["version"]
    cg_barrier = Barrier(2)

    def _patch_caregiver(suffix: str) -> tuple[int, dict[str, object]]:
        cg_barrier.wait()
        resp = client.patch(
            f"/api/v1/caregivers/{cg['id']}",
            headers=coord_a,
            json={"version": cg_version, "display_name": f"Caregiver Race {suffix}"},
        )
        return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_patch_caregiver, "One")
        f2 = pool.submit(_patch_caregiver, "Two")
        r1 = f1.result()
        r2 = f2.result()

    assert sorted([r1[0], r2[0]]) == [200, 409]
    winner = r1[1] if r1[0] == 200 else r2[1]
    assert winner["version"] == cg_version + 1
    cg_after = client.get(f"/api/v1/caregivers/{cg['id']}", headers=coord_a).json()
    assert cg_after["version"] == cg_version + 1
    assert cg_after["display_name"] == winner["display_name"]

    # 2. Concurrent Availability PATCH race with Barrier synchronization
    av = client.get(f"/api/v1/caregivers/{cg['id']}/availability", headers=coord_a).json()["items"][
        0
    ]
    av_version = av["version"]
    av_barrier = Barrier(2)

    def _patch_availability(new_status: str) -> tuple[int, dict[str, object]]:
        av_barrier.wait()
        resp = client.patch(
            f"/api/v1/availability/{av['id']}",
            headers=coord_a,
            json={"version": av_version, "availability_status": new_status},
        )
        return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        af1 = pool.submit(_patch_availability, "available")
        af2 = pool.submit(_patch_availability, "tentative")
        ar1 = af1.result()
        ar2 = af2.result()

    assert sorted([ar1[0], ar2[0]]) == [200, 409]
    av_winner = ar1[1] if ar1[0] == 200 else ar2[1]
    assert av_winner["version"] == av_version + 1

    # 3. Concurrent User deactivation race + atomic same-transaction session revocation
    from app.models.user import UserSession
    from app.services.auth_service import AuthService

    target_user = client.post(
        "/api/v1/users",
        headers=admin_a,
        json={
            "email": "race.user@northstar.synthetic",
            "display_name": "Race Condition User",
            "role": "researcher",
            "password": "RaceUserStrongPass#2026",
        },
    ).json()
    assert target_user["version"] == 1
    race_user_headers = _login_headers(
        client, "race.user@northstar.synthetic", "RaceUserStrongPass#2026"
    )
    assert client.get("/api/v1/auth/me", headers=race_user_headers).status_code == 200

    factory = build_session_factory(engine)
    with pytest.raises(RuntimeError, match="simulated"):
        with session_scope(factory) as rollback_session:
            svc = AuthService(rollback_session, _settings)

            def _failing_revoke(**_kwargs: object) -> None:
                raise RuntimeError("simulated session revocation failure")

            svc._users.revoke_all_for_user = _failing_revoke  # type: ignore[method-assign]
            svc.update_user_status(
                agency_id=UUID(target_user["agency_id"]),
                user_id=UUID(target_user["id"]),
                status="inactive",
                expected_version=1,
            )

    with Session(engine) as check_sess:
        reloaded_u = check_sess.get(User, UUID(target_user["id"]))
        assert reloaded_u is not None and reloaded_u.version == 1 and reloaded_u.status == "active"

    user_barrier = Barrier(2)

    def _deactivate_user() -> tuple[int, dict[str, object]]:
        user_barrier.wait()
        resp = client.patch(
            f"/api/v1/users/{target_user['id']}",
            headers=admin_a,
            json={"status": "inactive", "version": 1},
        )
        return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        uf1 = pool.submit(_deactivate_user)
        uf2 = pool.submit(_deactivate_user)
        ur1 = uf1.result()
        ur2 = uf2.result()

    assert sorted([ur1[0], ur2[0]]) == [200, 409]
    user_winner = ur1[1] if ur1[0] == 200 else ur2[1]
    assert user_winner["version"] == 2 and user_winner["status"] == "inactive"
    assert client.get("/api/v1/auth/me", headers=race_user_headers).status_code == 401
    with Session(engine) as verify_sess:
        active_sess = verify_sess.scalar(
            select(UserSession).where(
                UserSession.user_id == UUID(target_user["id"]),
                UserSession.revoked_at.is_(None),
            )
        )
        assert active_sess is None

    # 4. Concurrent direct PostgreSQL service sessions racing on Shift update
    from app.services.operational_service import OperationalService

    shift_items = client.get("/api/v1/shifts", headers=coord_a).json()["items"]
    shift = next(item for item in shift_items if item["status"] != "archived")
    shift_id = UUID(shift["id"])
    agency_id = UUID(shift["agency_id"])
    current_shift_ver = int(shift["version"])
    shift_barrier = Barrier(2)

    def _service_shift_race(urgency: str) -> str:
        with session_scope(factory) as session:
            shift_barrier.wait()
            try:
                updated = OperationalService(session).update_shift(
                    agency_id=agency_id,
                    shift_id=shift_id,
                    expected_version=current_shift_ver,
                    urgency=urgency,
                )
                return f"ok:{updated.version}:{updated.urgency}"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        sf1 = pool.submit(_service_shift_race, "low")
        sf2 = pool.submit(_service_shift_race, "medium")
        sr1 = sf1.result()
        sr2 = sf2.result()

    assert sorted([sr1, sr2])[0] == "conflict"
    assert sorted([sr1, sr2])[1].startswith(f"ok:{current_shift_ver + 1}:")

    # 5. Concurrent Shift archival race with Barrier synchronization (no double increment)
    client_a = client.get("/api/v1/clients", headers=coord_a).json()["items"][0]
    arch_shift = client.post(
        "/api/v1/shifts",
        headers=coord_a,
        json={
            "client_id": client_a["id"],
            "external_ref": "SHF-A-ARCH-RACE",
            "start_at": datetime(2026, 12, 24, 9, 0, tzinfo=UTC).isoformat(),
            "end_at": datetime(2026, 12, 24, 13, 0, tzinfo=UTC).isoformat(),
            "service_region": "Central",
            "status": "scheduled",
        },
    ).json()
    arch_barrier = Barrier(2)

    def _archive_race() -> tuple[int, dict[str, object]]:
        arch_barrier.wait()
        resp = client.post(
            f"/api/v1/shifts/{arch_shift['id']}/archive",
            headers=coord_a,
            json={"version": 1},
        )
        return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        arf1 = pool.submit(_archive_race)
        arf2 = pool.submit(_archive_race)
        ar_res1 = arf1.result()
        ar_res2 = arf2.result()

    assert sorted([ar_res1[0], ar_res2[0]]) == [200, 409]
    arch_winner = ar_res1[1] if ar_res1[0] == 200 else ar_res2[1]
    assert arch_winner["status"] == "archived"
    assert arch_winner["version"] == 2
    assert (
        client.post(
            f"/api/v1/shifts/{arch_shift['id']}/assignments",
            headers=coord_a,
            json={
                "caregiver_id": cg["id"],
                "status": "proposed",
                "assignment_start_at": datetime(2026, 12, 24, 9, 0, tzinfo=UTC).isoformat(),
                "assignment_end_at": datetime(2026, 12, 24, 13, 0, tzinfo=UTC).isoformat(),
            },
        ).status_code
        == 409
    )


def test_06_cookie_csrf_logout_generic_login_errors_and_user_pagination(
    api_test_env: tuple[Engine, Settings, TestClient],
) -> None:
    _engine, test_settings, api_client = api_test_env
    get_login_rate_limiter().reset()

    # Generic login failure messages (missing account vs wrong password vs inactive account)
    missing_resp = api_client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@northstar.synthetic", "password": "SomePassword#2026"},
    )
    wrong_pw_resp = api_client.post(
        "/api/v1/auth/login",
        json={"email": "coord.a@northstar.synthetic", "password": "WrongPassword#2026"},
    )
    assert missing_resp.status_code == 401
    assert wrong_pw_resp.status_code == 401
    assert missing_resp.json()["error"]["message"] == "Invalid email or password"
    assert wrong_pw_resp.json()["error"]["message"] == "Invalid email or password"

    # Spoofed X-Forwarded-For does not bypass IP rate limit when trusted_proxy_ips is empty
    get_login_rate_limiter().reset()
    for idx in range(5):
        r = api_client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": f"203.0.113.{10 + idx}"},
            json={"email": "victim.ip@northstar.synthetic", "password": "wrong"},
        )
        assert r.status_code == 401
    blocked = api_client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "198.51.100.250"},
        json={"email": "victim.ip@northstar.synthetic", "password": "wrong"},
    )
    assert blocked.status_code == 429
    get_login_rate_limiter().reset()

    # Dedicated TestClient to verify pure HttpOnly cookie + Origin + CSRF lifecycle
    cookie_app = create_app(test_settings)
    with TestClient(cookie_app) as browser:
        login_resp = browser.post(
            "/api/v1/auth/login",
            headers={"Origin": "http://localhost:5173"},
            json={"email": "coord.a@northstar.synthetic", "password": "CoordinatorPass#2026"},
        )
        assert login_resp.status_code == 200
        assert "access_token" not in login_resp.json()
        assert "no-store" in login_resp.headers.get("cache-control", "")
        csrf_token = login_resp.json()["csrf_token"]
        assert csrf_token
        assert test_settings.auth_session_cookie_name in login_resp.cookies
        assert test_settings.auth_csrf_cookie_name in login_resp.cookies

        set_cookie_headers = login_resp.headers.get_list("set-cookie")
        session_cookie_header = next(
            h
            for h in set_cookie_headers
            if h.startswith(f"{test_settings.auth_session_cookie_name}=")
        )
        assert "httponly" in session_cookie_header.lower()
        assert "samesite=lax" in session_cookie_header.lower()

        # GET /auth/me works via cookie alone and restores CSRF token
        me_resp = browser.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        assert "no-store" in me_resp.headers.get("cache-control", "")
        assert me_resp.json()["csrf_token"] == csrf_token

        # State-changing POST with cookie but untrusted Origin -> 403 FORBIDDEN
        bad_origin = browser.post(
            "/api/v1/clients",
            headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf_token},
            json={
                "synthetic_code": "CL-BAD-ORIGIN",
                "display_name": "Evil Origin Client",
                "service_region": "North",
                "service_address_synthetic": "200 Maple St",
            },
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["error"]["message"] == "Untrusted request origin"

        # State-changing POST with untrusted Referer (when Origin omitted) -> 403 FORBIDDEN
        bad_referer = browser.post(
            "/api/v1/clients",
            headers={"Referer": "https://evil.example/form", "X-CSRF-Token": csrf_token},
            json={
                "synthetic_code": "CL-BAD-REF",
                "display_name": "Evil Referer Client",
                "service_region": "North",
                "service_address_synthetic": "200 Maple St",
            },
        )
        assert bad_referer.status_code == 403

        # State-changing POST with cookie + trusted Origin but NO X-CSRF-Token -> 403 FORBIDDEN
        no_csrf = browser.post(
            "/api/v1/clients",
            headers={"Origin": "http://localhost:5173"},
            json={
                "synthetic_code": "CL-CSRF-FAIL",
                "display_name": "Blocked Client",
                "service_region": "North",
                "service_address_synthetic": "200 Maple St",
            },
        )
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "FORBIDDEN"

        # State-changing POST with wrong X-CSRF-Token -> 403 FORBIDDEN
        bad_csrf = browser.post(
            "/api/v1/clients",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "invalid-csrf-token"},
            json={
                "synthetic_code": "CL-CSRF-FAIL-2",
                "display_name": "Blocked Client 2",
                "service_region": "North",
                "service_address_synthetic": "201 Maple St",
            },
        )
        assert bad_csrf.status_code == 403

        # State-changing POST with trusted Origin + valid X-CSRF-Token succeeds
        ok_csrf = browser.post(
            "/api/v1/clients",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf_token},
            json={
                "synthetic_code": "CL-CSRF-OK",
                "display_name": "Cookie Auth Client",
                "service_region": "North",
                "service_address_synthetic": "202 Maple St",
            },
        )
        assert ok_csrf.status_code == 201

        # Logout requires valid CSRF token + Origin on cookie auth, revokes session & clears cookies
        logout_no_csrf = browser.post(
            "/api/v1/auth/logout",
            headers={"Origin": "http://localhost:5173"},
        )
        assert logout_no_csrf.status_code == 403

        old_session_cookie = browser.cookies.get(test_settings.auth_session_cookie_name)
        assert old_session_cookie is not None

        logout_ok = browser.post(
            "/api/v1/auth/logout",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf_token},
        )
        assert logout_ok.status_code == 200
        assert browser.get("/api/v1/auth/me").status_code == 401

        # Even if client replays old session cookie + old CSRF token, server DB revocation rejects
        browser.cookies.set(test_settings.auth_session_cookie_name, old_session_cookie)
        browser.cookies.set(test_settings.auth_csrf_cookie_name, csrf_token)
        assert browser.get("/api/v1/auth/me").status_code == 401
        replay_mutation = browser.post(
            "/api/v1/clients",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf_token},
            json={
                "synthetic_code": "CL-REPLAY",
                "display_name": "Replayed Client",
                "service_region": "North",
                "service_address_synthetic": "203 Maple St",
            },
        )
        assert replay_mutation.status_code == 401

    # Staging/production cookie policy: Secure; SameSite=None and Origin required on mutations
    prod_settings = Settings(
        app_env="staging",
        database_url=test_settings.database_url,
        auth_secret_key=test_settings.auth_secret_key,
        cors_origins="https://careops-ai.pages.dev",
    )
    with TestClient(
        create_app(prod_settings), base_url="https://api.render.example"
    ) as prod_client:
        prod_login = prod_client.post(
            "/api/v1/auth/login",
            headers={"Origin": "https://careops-ai.pages.dev"},
            json={"email": "coord.a@northstar.synthetic", "password": "CoordinatorPass#2026"},
        )
        assert prod_login.status_code == 200
        prod_csrf = prod_login.json()["csrf_token"]
        prod_cookie_hdr = next(
            h
            for h in prod_login.headers.get_list("set-cookie")
            if h.startswith(f"{prod_settings.auth_session_cookie_name}=")
        )
        assert "httponly" in prod_cookie_hdr.lower()
        assert "secure" in prod_cookie_hdr.lower()
        assert "samesite=none" in prod_cookie_hdr.lower()

        missing_origin = prod_client.post(
            "/api/v1/clients",
            headers={"X-CSRF-Token": prod_csrf},
            json={
                "synthetic_code": "CL-NO-ORIGIN",
                "display_name": "No Origin Prod",
                "service_region": "North",
                "service_address_synthetic": "204 Maple St",
            },
        )
        assert missing_origin.status_code == 403

    # DB-level User pagination & filtering (admin.a, coord.a, race.user, researcher.a => 4 users)
    admin_headers = _login_headers(
        api_client, "admin.a@northstar.synthetic", "NorthstarAdminPass#2026"
    )
    page1 = api_client.get("/api/v1/users?limit=2&offset=0", headers=admin_headers)
    assert page1.status_code == 200
    assert "no-store" in page1.headers.get("cache-control", "")
    assert len(page1.json()["items"]) == 2
    assert page1.json()["pagination"] == {"total": 4, "limit": 2, "offset": 0}

    page2 = api_client.get("/api/v1/users?limit=2&offset=2", headers=admin_headers)
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 2
    assert page2.json()["pagination"] == {"total": 4, "limit": 2, "offset": 2}
    assert {u["id"] for u in page1.json()["items"]}.isdisjoint(
        {u["id"] for u in page2.json()["items"]}
    )

    filtered = api_client.get("/api/v1/users?role=coordinator", headers=admin_headers)
    assert filtered.status_code == 200
    assert filtered.json()["pagination"]["total"] == 1
    assert filtered.json()["items"][0]["email"] == "coord.a@northstar.synthetic"
