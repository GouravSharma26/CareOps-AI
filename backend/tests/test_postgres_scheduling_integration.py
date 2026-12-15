"""PostgreSQL integration tests for Milestone 3 Scheduling Intelligence."""

import os
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.cli.bootstrap_admin import bootstrap_admin_from_env
from app.evaluation.scheduling_benchmark import build_problems_from_agency_db
from app.infrastructure.config import Settings, get_settings
from app.infrastructure.db import dispose_cached_engines, normalize_psycopg_url, requires_ssl
from app.main import create_app
from app.models.agency import Agency
from app.models.scheduling import SchedulingRecommendation
from app.models.shift import Shift, ShiftAssignment
from app.services.rate_limit import get_login_rate_limiter
from app.simulation.seed import run_seed

pytestmark = pytest.mark.postgres

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ALEMBIC_INI = _REPO_ROOT / "backend" / "alembic.ini"
_SCHED_TEST_DB = "careops_ai_sched_test"
_TEST_JWT_SECRET = "test-only-sched-integration-secret-32c"  # noqa: S105


def _resolve_sched_test_db_urls() -> tuple[str, str]:
    raw_url = os.getenv("TEST_DATABASE_URL") or get_settings().database_url.get_secret_value()
    normalized = normalize_psycopg_url(raw_url)
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").lower()
    if requires_ssl(normalized) or "neon.tech" in host:
        pytest.skip("Refusing to run destructive test DB recreation against Neon/SSL database")
    if host not in {"localhost", "127.0.0.1", "postgres"}:
        pytest.skip(f"Refusing to run destructive test DB recreation on non-local host '{host}'")

    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_db_url = urlunparse(parsed._replace(path=f"/{_SCHED_TEST_DB}"))
    return admin_url, test_db_url


@pytest.fixture(scope="module")
def sched_test_env() -> Iterator[tuple[Engine, Settings, TestClient, dict[str, object]]]:
    """Create empty `careops_ai_sched_test`, test 0004<->0005 migrations, seed small profile."""
    admin_url, test_db_url = _resolve_sched_test_db_urls()
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": _SCHED_TEST_DB},
            )
            conn.execute(text("DROP DATABASE IF EXISTS careops_ai_sched_test"))
            conn.execute(text("CREATE DATABASE careops_ai_sched_test"))
    except Exception as exc:
        admin_engine.dispose()
        pytest.skip(
            f"Local PostgreSQL unavailable for sched integration tests: {type(exc).__name__}"
        )

    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", test_db_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0004")
    command.upgrade(cfg, "head")

    dispose_cached_engines()
    get_login_rate_limiter().reset()

    run_seed(profile="small", seed=42, database_url=test_db_url)

    test_settings = Settings(
        app_env="test",
        database_url=SecretStr(test_db_url),
        auth_secret_key=SecretStr(_TEST_JWT_SECRET),
        auth_access_token_expire_minutes=30,
        auth_login_rate_limit_max_attempts=50,
        auth_login_rate_limit_window_seconds=60,
    )
    engine = create_engine(test_db_url)
    app = create_app(test_settings)
    client = TestClient(app)

    with Session(engine) as session:
        agencies = session.scalars(select(Agency).order_by(Agency.slug.asc())).all()
        assert len(agencies) >= 2
        agency_a, agency_b = agencies[0], agencies[1]
        open_shifts_a = session.scalars(
            select(Shift)
            .where(
                Shift.agency_id == agency_a.id,
                Shift.status.in_(("uncovered", "scheduled", "in_recovery")),
            )
            .order_by(Shift.start_at.asc())
        ).all()
        open_shift_b = session.scalar(
            select(Shift)
            .where(
                Shift.agency_id == agency_b.id,
                Shift.status.in_(("uncovered", "scheduled", "in_recovery")),
            )
            .order_by(Shift.start_at.asc())
        )
        assert open_shifts_a
        assert open_shift_b is not None

    ctx: dict[str, object] = {
        "db_url": test_db_url,
        "agency_a_id": agency_a.id,
        "agency_a_slug": agency_a.slug,
        "agency_b_id": agency_b.id,
        "agency_b_slug": agency_b.slug,
        "open_shift_a_id": open_shifts_a[0].id,
        "open_shift_a2_id": open_shifts_a[-1].id,
        "open_shift_b_id": open_shift_b.id,
    }
    try:
        yield engine, test_settings, client, ctx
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
                {"db_name": _SCHED_TEST_DB},
            )
            conn.execute(text("DROP DATABASE IF EXISTS careops_ai_sched_test"))
        admin_engine.dispose()


def _login_bearer(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password, "delivery_mode": "bearer"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_01_retrieval_recall_and_agency_scoped_candidates(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _settings, client, ctx = sched_test_env
    db_url = str(ctx["db_url"])
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    shift_a_id = UUID(str(ctx["open_shift_a_id"]))
    shift_b_id = UUID(str(ctx["open_shift_b_id"]))

    # Verify CandidateRetrievalEngine achieves 100% recall against exhaustive DB scan
    with Session(engine) as session:
        problems, recall = build_problems_from_agency_db(session=session, agency_id=agency_a_id)
        assert problems
        assert recall == 1.0

    # Attach admin, coordinator, and researcher to seeded Agency A and admin to Agency B
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "sched.admin.a@northstar.synthetic")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "SchedAdminPass#2026")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_NAME", "Sched Admin A")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_SLUG", str(ctx["agency_a_slug"]))
    bootstrap_admin_from_env(database_url=db_url)

    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "sched.admin.b@harbor.synthetic")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "SchedAdminPassB#2026")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_NAME", "Sched Admin B")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_SLUG", str(ctx["agency_b_slug"]))
    bootstrap_admin_from_env(database_url=db_url)

    admin_a_headers = _login_bearer(
        client, "sched.admin.a@northstar.synthetic", "SchedAdminPass#2026"
    )
    coord_resp = client.post(
        "/api/v1/users",
        headers=admin_a_headers,
        json={
            "email": "sched.coord.a@northstar.synthetic",
            "display_name": "Sched Coordinator A",
            "role": "coordinator",
            "password": "SchedCoordPass#2026",
        },
    )
    assert coord_resp.status_code == 201, coord_resp.text

    res_resp = client.post(
        "/api/v1/users",
        headers=admin_a_headers,
        json={
            "email": "sched.researcher.a@northstar.synthetic",
            "display_name": "Sched Researcher A",
            "role": "researcher",
            "password": "SchedResearchPass#2026",
        },
    )
    assert res_resp.status_code == 201, res_resp.text

    coord_headers = _login_bearer(
        client, "sched.coord.a@northstar.synthetic", "SchedCoordPass#2026"
    )
    researcher_headers = _login_bearer(
        client, "sched.researcher.a@northstar.synthetic", "SchedResearchPass#2026"
    )

    # Researcher and Coordinator can inspect candidates in Agency A
    cand_resp = client.get(
        f"/api/v1/shifts/{shift_a_id}/candidates",
        headers=researcher_headers,
    )
    assert cand_resp.status_code == 200, cand_resp.text
    cand_body = cand_resp.json()
    assert cand_body["shift_id"] == str(shift_a_id)
    assert cand_body["retrieved_count"] >= cand_body["eligible_count"] >= 0
    assert cand_body["candidates"]
    for item in cand_body["candidates"]:
        assert len(item["rule_checks"]) == 8

    # Cross-agency candidate lookup is strictly isolated (404)
    cross_resp = client.get(
        f"/api/v1/shifts/{shift_b_id}/candidates",
        headers=coord_headers,
    )
    assert cross_resp.status_code == 404


def test_02_recommendations_superseding_rbac_and_no_auto_assign(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, client, ctx = sched_test_env
    shift_a_id = UUID(str(ctx["open_shift_a_id"]))

    coord_headers = _login_bearer(
        client, "sched.coord.a@northstar.synthetic", "SchedCoordPass#2026"
    )
    researcher_headers = _login_bearer(
        client, "sched.researcher.a@northstar.synthetic", "SchedResearchPass#2026"
    )

    with Session(engine) as session:
        initial_assignment_count = session.scalar(select(func.count()).select_from(ShiftAssignment))
        assert initial_assignment_count is not None

    # Researcher cannot generate recommendations or add credential requirements (403)
    forbidden_rec = client.post(
        f"/api/v1/shifts/{shift_a_id}/recommendations",
        headers=researcher_headers,
        json={"solver_mode": "ortools_cpsat", "persist": True},
    )
    assert forbidden_rec.status_code == 403

    forbidden_cred = client.post(
        f"/api/v1/shifts/{shift_a_id}/credential-requirements",
        headers=researcher_headers,
        json={"credential_type": "TB_SCREEN", "is_mandatory": True},
    )
    assert forbidden_cred.status_code == 403

    # Coordinator generates OR-Tools CP-SAT recommendation
    rec1_resp = client.post(
        f"/api/v1/shifts/{shift_a_id}/recommendations",
        headers=coord_headers,
        json={"solver_mode": "ortools_cpsat", "persist": True},
    )
    assert rec1_resp.status_code == 201, rec1_resp.text
    rec1 = rec1_resp.json()
    assert rec1["solver_mode"] == "ortools_cpsat"
    assert rec1["status"] == "proposed"
    assert rec1["explanation_summary"]
    assert "total_objective" in rec1["objective_breakdown_json"]

    # Generating a second recommendation supersedes the previous active proposal
    rec2_resp = client.post(
        f"/api/v1/shifts/{shift_a_id}/recommendations",
        headers=coord_headers,
        json={"solver_mode": "greedy_baseline", "persist": True},
    )
    assert rec2_resp.status_code == 201, rec2_resp.text
    rec2 = rec2_resp.json()
    assert rec2["id"] != rec1["id"]
    assert rec2["status"] == "proposed"

    # Researcher can list historical recommendations; first is now superseded
    list_resp = client.get(
        f"/api/v1/shifts/{shift_a_id}/recommendations",
        headers=researcher_headers,
    )
    assert list_resp.status_code == 200, list_resp.text
    items = list_resp.json()["items"]
    statuses_by_id = {item["id"]: item["status"] for item in items}
    assert statuses_by_id[rec1["id"]] == "superseded"
    assert statuses_by_id[rec2["id"]] == "proposed"

    # Invariant: no assignments were auto-confirmed by recommendation generation
    with Session(engine) as session:
        after_assignment_count = session.scalar(select(func.count()).select_from(ShiftAssignment))
        assert after_assignment_count == initial_assignment_count


def test_03_custom_credential_requirement_blocks_unverified_candidates(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    _engine, _settings, client, ctx = sched_test_env
    shift_a2_id = UUID(str(ctx["open_shift_a2_id"]))
    coord_headers = _login_bearer(
        client, "sched.coord.a@northstar.synthetic", "SchedCoordPass#2026"
    )

    add_cred = client.post(
        f"/api/v1/shifts/{shift_a2_id}/credential-requirements",
        headers=coord_headers,
        json={"credential_type": "TB_SCREEN", "is_mandatory": True},
    )
    assert add_cred.status_code == 201, add_cred.text
    assert add_cred.json()["credential_type"] == "TB_SCREEN"

    # Every caregiver lacks TB_SCREEN => fail-closed unknown => 0 eligible, infeasible explanation
    cand_resp = client.get(
        f"/api/v1/shifts/{shift_a2_id}/candidates",
        headers=coord_headers,
    )
    assert cand_resp.status_code == 200
    body = cand_resp.json()
    assert body["eligible_count"] == 0
    assert body["unknown_by_rule"].get("REQUIRED_CREDENTIALS", 0) > 0
    assert body["uncovered_explanation"] is not None


def test_04_batch_optimize_and_agency_benchmark_endpoints(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, client, _ctx = sched_test_env
    coord_headers = _login_bearer(
        client, "sched.coord.a@northstar.synthetic", "SchedCoordPass#2026"
    )
    researcher_headers = _login_bearer(
        client, "sched.researcher.a@northstar.synthetic", "SchedResearchPass#2026"
    )

    with Session(engine) as session:
        before_assignments = session.scalar(select(func.count()).select_from(ShiftAssignment))

    batch_resp = client.post(
        "/api/v1/scheduling/optimize-batch",
        headers=coord_headers,
        json={"solver_mode": "ortools_cpsat", "persist": True},
    )
    assert batch_resp.status_code == 200, batch_resp.text
    batch = batch_resp.json()
    assert batch["solver_mode"] == "ortools_cpsat"
    assert batch["total_required_slots"] > 0
    assert batch["shifts"]

    # Assignments still untouched; only recommendations persisted
    with Session(engine) as session:
        after_assignments = session.scalar(select(func.count()).select_from(ShiftAssignment))
        rec_count = session.scalar(select(func.count()).select_from(SchedulingRecommendation))
        assert after_assignments == before_assignments
        assert rec_count is not None and rec_count >= len(batch["shifts"])

    # Paired benchmark endpoint works for researcher and compares Greedy vs OR-Tools
    bench_resp = client.post(
        "/api/v1/scheduling/benchmark",
        headers=researcher_headers,
    )
    assert bench_resp.status_code == 200, bench_resp.text
    bench = bench_resp.json()
    assert bench["greedy"]["compliance_violations"] == 0
    assert bench["ortools_cpsat"]["compliance_violations"] == 0
    assert bench["ortools_cpsat"]["retrieval_recall"] == 1.0
    assert (
        bench["ortools_cpsat"]["objective_breakdown"]["total_objective"]
        <= bench["greedy"]["objective_breakdown"]["total_objective"]
    )
