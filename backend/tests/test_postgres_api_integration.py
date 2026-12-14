"""PostgreSQL-backed FastAPI integration tests for Milestone 2 operational APIs."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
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
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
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

    # Unauthenticated request -> 401
    unauth_me = client.get("/api/v1/auth/me")
    assert unauth_me.status_code == 401
    assert unauth_me.json()["error"]["code"] == "UNAUTHORIZED"

    # Malformed token -> 401
    bad_me = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt.value"})
    assert bad_me.status_code == 401

    # Valid login -> 200 + token
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "admin.a@northstar.synthetic", "password": "NorthstarAdminPass#2026"},
    )
    assert login_resp.status_code == 200
    body = login_resp.json()
    assert body["user"]["role"] == "admin"
    assert body["user"]["agency_name"] == "Northstar Home Care"
    assert "password_hash" not in body["user"]

    headers = {"Authorization": f"Bearer {body['access_token']}"}
    me_resp = client.get("/api/v1/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "admin.a@northstar.synthetic"

    # Logout revokes session -> subsequent /auth/me fails 401
    logout_resp = client.post("/api/v1/auth/logout", headers=headers)
    assert logout_resp.status_code == 200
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

    def _fire_cancel() -> tuple[int, bool, str]:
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
    def _fire_patch() -> int:
        resp = client.patch(
            f"/api/v1/shifts/{shift2['id']}",
            headers=coord_a,
            json={"version": 2, "urgency": "critical"},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        p1 = pool.submit(_fire_patch).result()
        p2 = pool.submit(_fire_patch).result()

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
