"""PostgreSQL integration tests for Milestone 3 Scheduling Intelligence."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cli.bootstrap_admin import bootstrap_admin_from_env
from app.domain.scheduling.retrieval import CandidateRetrievalEngine
from app.evaluation.scheduling_benchmark import build_problems_from_agency_db
from app.infrastructure.config import Settings, get_settings
from app.infrastructure.db import dispose_cached_engines, normalize_psycopg_url, requires_ssl
from app.main import create_app
from app.models.agency import Agency
from app.models.availability import CaregiverAvailability
from app.models.caregiver import Caregiver
from app.models.client import Client
from app.models.scheduling import SchedulingRecommendation
from app.models.shift import Shift, ShiftAssignment
from app.schemas.agency import AgencyUpdate
from app.services.errors import ConflictError
from app.services.operational_service import OperationalService
from app.services.rate_limit import get_login_rate_limiter
from app.services.scheduling_service import SchedulingService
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
    command.downgrade(cfg, "0006")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0005")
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
        assert len(item["rule_checks"]) == 9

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
        <= (bench["greedy"]["objective_breakdown"]["total_objective"])
    )


def test_05_concurrent_recommendation_serialization_and_unique_active_index(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, _client, ctx = sched_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    shift_a_id = UUID(str(ctx["open_shift_a_id"]))

    with Session(engine) as session:
        initial_assignments = session.scalar(select(func.count()).select_from(ShiftAssignment))

    # 1) Database partial unique index rejects two active rows for the same shift
    with Session(engine) as session:
        with pytest.raises(IntegrityError):
            session.add(
                SchedulingRecommendation(
                    agency_id=agency_a_id,
                    shift_id=shift_a_id,
                    solver_mode="ortools_cpsat",
                    solver_termination_status="OPTIMAL",
                    coverage_outcome="full",
                    status="proposed",
                    shift_version_snapshot=1,
                    credential_policy_hash="test",
                    required_slots=1,
                    filled_slots=1,
                    objective_value=0,
                    objective_breakdown_json={},
                    compliance_summary_json={},
                    recommendations_json={},
                    infeasibility_reason=None,
                    explanation_summary="duplicate active test",
                    runtime_ms=1.0,
                    created_by_actor="test",
                )
            )
            session.flush()
        session.rollback()

    # 2) Barrier-synchronized concurrent single-shift recommendation generation leaves 1 active row
    barrier = Barrier(2)

    def _worker(mode: str) -> str:
        barrier.wait(timeout=10)
        with Session(engine) as session:
            rec = SchedulingService(session).generate_shift_recommendation(
                agency_id=agency_a_id,
                shift_id=shift_a_id,
                actor_id=f"thread:{mode}",
                solver_mode=mode,  # type: ignore[arg-type]
                persist=True,
            )
            return str(rec.id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_worker, "ortools_cpsat")
        f2 = pool.submit(_worker, "greedy_baseline")
        id1 = f1.result(timeout=20)
        id2 = f2.result(timeout=20)
    assert id1 != id2

    with Session(engine) as session:
        active_count = session.scalar(
            select(func.count())
            .select_from(SchedulingRecommendation)
            .where(
                SchedulingRecommendation.shift_id == shift_a_id,
                SchedulingRecommendation.status.in_(
                    ("proposed", "partial", "uncovered", "infeasible")
                ),
            )
        )
        assert active_count == 1
        assert session.scalar(select(func.count()).select_from(ShiftAssignment)) == (
            initial_assignments
        )

    # 3) Concurrent batch recommendation generation leaves at most 1 active row per shift
    batch_barrier = Barrier(2)

    def _batch_worker(mode: str) -> UUID:
        batch_barrier.wait(timeout=10)
        with Session(engine) as session:
            res = SchedulingService(session).optimize_batch(
                agency_id=agency_a_id,
                actor_id=f"batch:{mode}",
                solver_mode=mode,  # type: ignore[arg-type]
                persist=True,
            )
            return res.batch_run_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        b1 = pool.submit(_batch_worker, "ortools_cpsat")
        b2 = pool.submit(_batch_worker, "greedy_baseline")
        b1.result(timeout=20)
        b2.result(timeout=20)

    with Session(engine) as session:
        rows = session.execute(
            select(SchedulingRecommendation.shift_id, func.count())
            .where(
                SchedulingRecommendation.agency_id == agency_a_id,
                SchedulingRecommendation.status.in_(
                    ("proposed", "partial", "uncovered", "infeasible")
                ),
            )
            .group_by(SchedulingRecommendation.shift_id)
        ).all()
        assert rows
        assert all(cnt == 1 for _sid, cnt in rows)


def test_06_freshness_version_credential_policy_and_atomic_batch_rollback(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, client, ctx = sched_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    shift_a_id = UUID(str(ctx["open_shift_a_id"]))
    shift_a2_id = UUID(str(ctx["open_shift_a2_id"]))
    assert shift_a_id != shift_a2_id

    coord_headers = _login_bearer(
        client, "sched.coord.a@northstar.synthetic", "SchedCoordPass#2026"
    )

    # 1) Generating a fresh recommendation, then adding a credential requirement supersedes it
    rec_resp = client.post(
        f"/api/v1/shifts/{shift_a_id}/recommendations",
        headers=coord_headers,
        json={"solver_mode": "ortools_cpsat", "persist": True},
    )
    assert rec_resp.status_code == 201
    rec_id = UUID(rec_resp.json()["id"])

    add_cred = client.post(
        f"/api/v1/shifts/{shift_a_id}/credential-requirements",
        headers=coord_headers,
        json={"credential_type": "DEMENTIA_CERT", "is_mandatory": True},
    )
    assert add_cred.status_code == 201
    with Session(engine) as session:
        rec_row = session.get(SchedulingRecommendation, rec_id)
        assert rec_row is not None
        assert rec_row.status == "superseded"

    # 2) Re-generate active proposal, then test interleaved credential change mid-flight
    with Session(engine) as session:
        baseline_rec = SchedulingService(session).generate_shift_recommendation(
            agency_id=agency_a_id,
            shift_id=shift_a_id,
            actor_id="coord:freshness",
            persist=True,
        )
        assert baseline_rec.id is not None

    def _inject_cred_mid_flight(_sids: list[UUID]) -> None:
        with Session(engine) as other:
            SchedulingService(other).add_shift_credential_requirement(
                agency_id=agency_a_id,
                shift_id=shift_a_id,
                credential_type="INTERLEAVED_CERT",
                is_mandatory=True,
            )

    with Session(engine) as session:
        with pytest.raises(ConflictError, match="Credential policy"):
            SchedulingService(session).generate_shift_recommendation(
                agency_id=agency_a_id,
                shift_id=shift_a_id,
                actor_id="coord:stale-cred",
                persist=True,
                before_persist_hook=_inject_cred_mid_flight,
            )

    # 3) Interleaved shift modification between retrieval & persistence -> 409 Conflict, rolls back
    def _bump_shift_version_mid_flight(_sids: list[UUID]) -> None:
        with Session(engine) as other:
            sh = other.scalar(
                select(Shift).where(Shift.id == shift_a_id, Shift.agency_id == agency_a_id)
            )
            assert sh is not None
            sh.version += 1
            other.commit()

    with Session(engine) as session:
        with pytest.raises(ConflictError, match="modified concurrently"):
            SchedulingService(session).generate_shift_recommendation(
                agency_id=agency_a_id,
                shift_id=shift_a_id,
                actor_id="coord:stale-version",
                persist=True,
                before_persist_hook=_bump_shift_version_mid_flight,
            )

    # 4) Failure during batch persistence rolls back the ENTIRE batch (first shift NOT persisted!)
    with Session(engine) as session:
        before_total = session.scalar(select(func.count()).select_from(SchedulingRecommendation))

    def _fail_second_shift_in_batch(sids: list[UUID]) -> None:
        assert len(sids) >= 2
        with Session(engine) as other:
            sh = other.scalar(
                select(Shift).where(Shift.id == sids[-1], Shift.agency_id == agency_a_id)
            )
            assert sh is not None
            sh.version += 1
            other.commit()

    with Session(engine) as session:
        with pytest.raises(ConflictError):
            SchedulingService(session).optimize_batch(
                agency_id=agency_a_id,
                actor_id="coord:atomic-batch-fail",
                shift_ids=[shift_a_id, shift_a2_id],
                persist=True,
                before_persist_hook=_fail_second_shift_in_batch,
            )

    with Session(engine) as session:
        after_total = session.scalar(select(func.count()).select_from(SchedulingRecommendation))
        assert after_total == before_total


def test_07_sql_coarse_filtering_historical_per_shift_continuity_and_null_recall(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, _client, ctx = sched_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    shift_a2_id = UUID(str(ctx["open_shift_a2_id"]))

    with Session(engine) as session:
        # 1) Empty ground-truth eligible set (shift_a2_id requires TB_SCREEN) -> recall is None
        problems_empty, recall_empty = build_problems_from_agency_db(
            session=session, agency_id=agency_a_id, shift_ids=[shift_a2_id]
        )
        assert problems_empty
        assert recall_empty is None

        # 2) Build a fresh active caregiver + client timeline testing:
        #    - SQL coarse filter excluding inactive caregivers
        #    - Per-shift continuity counting ONLY confirmed/completed shifts BEFORE target start
        cg = session.scalar(
            select(Caregiver).where(
                Caregiver.agency_id == agency_a_id, Caregiver.status == "active"
            )
        )
        client_row = session.scalar(select(Client).where(Client.agency_id == agency_a_id))
        assert cg is not None and client_row is not None

        t0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
        # Make an inactive caregiver in same agency -> must NOT appear in narrowed coarse retrieval
        inactive_cg = Caregiver(
            id=uuid4(),
            agency_id=agency_a_id,
            synthetic_code="CG-INACTIVE-SQL",
            display_name="Inactive SQL Test",
            synthetic_phone="+1-555-0199",
            status="inactive",
            home_region=client_row.service_region,
            max_weekly_minutes=2400,
        )
        session.add(inactive_cg)
        session.flush()

        # Target shifts t1 (+10d) and t2 (+14d) for same client
        sh_t1 = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_row.id,
            external_ref="SH-CONT-T1",
            start_at=t0 + timedelta(days=10),
            end_at=t0 + timedelta(days=10, hours=3),
            timezone="America/New_York",
            service_region=client_row.service_region,
            status="uncovered",
            urgency="high",
            required_staff_count=1,
        )
        sh_t2 = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_row.id,
            external_ref="SH-CONT-T2",
            start_at=t0 + timedelta(days=14),
            end_at=t0 + timedelta(days=14, hours=3),
            timezone="America/New_York",
            service_region=client_row.service_region,
            status="uncovered",
            urgency="high",
            required_staff_count=1,
        )
        # Historical visit BEFORE t1 (+9d), BETWEEN t1 & t2 (+12d), and AFTER t2 (+16d)
        sh_past1 = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_row.id,
            external_ref="SH-CONT-PAST1",
            start_at=t0 + timedelta(days=9),
            end_at=t0 + timedelta(days=9, hours=3),
            timezone="America/New_York",
            service_region=client_row.service_region,
            status="completed",
            urgency="low",
            required_staff_count=1,
        )
        sh_mid = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_row.id,
            external_ref="SH-CONT-MID",
            start_at=t0 + timedelta(days=12),
            end_at=t0 + timedelta(days=12, hours=3),
            timezone="America/New_York",
            service_region=client_row.service_region,
            status="completed",
            urgency="low",
            required_staff_count=1,
        )
        sh_future = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_row.id,
            external_ref="SH-CONT-FUT",
            start_at=t0 + timedelta(days=16),
            end_at=t0 + timedelta(days=16, hours=3),
            timezone="America/New_York",
            service_region=client_row.service_region,
            status="assigned",
            urgency="low",
            required_staff_count=1,
        )
        session.add_all([sh_t1, sh_t2, sh_past1, sh_mid, sh_future])
        session.flush()

        session.add_all(
            [
                ShiftAssignment(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    shift_id=sh_past1.id,
                    caregiver_id=cg.id,
                    status="completed",
                    assignment_start_at=sh_past1.start_at,
                    assignment_end_at=sh_past1.end_at,
                ),
                ShiftAssignment(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    shift_id=sh_mid.id,
                    caregiver_id=cg.id,
                    status="completed",
                    assignment_start_at=sh_mid.start_at,
                    assignment_end_at=sh_mid.end_at,
                ),
                ShiftAssignment(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    shift_id=sh_future.id,
                    caregiver_id=cg.id,
                    status="confirmed",
                    assignment_start_at=sh_future.start_at,
                    assignment_end_at=sh_future.end_at,
                ),
                CaregiverAvailability(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    caregiver_id=cg.id,
                    start_at=sh_t1.start_at - timedelta(hours=1),
                    end_at=sh_t1.end_at + timedelta(hours=1),
                    availability_status="available",
                ),
                CaregiverAvailability(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    caregiver_id=cg.id,
                    start_at=sh_t2.start_at - timedelta(hours=1),
                    end_at=sh_t2.end_at + timedelta(hours=1),
                    availability_status="available",
                ),
            ]
        )
        session.commit()

        batches = CandidateRetrievalEngine(session).retrieve_for_shifts(
            agency_id=agency_a_id,
            shift_ids=[sh_t1.id, sh_t2.id],
            include_all_for_audit=False,
        )
        b_t1 = batches[sh_t1.id]
        b_t2 = batches[sh_t2.id]
        assert inactive_cg.id not in {c.caregiver_id for c in b_t1.retrieved_candidates}
        assert b_t1.excluded_by_pre_filter.get("inactive_or_on_leave", 0) >= 1

        cg_snap_t1 = next(c for c in b_t1.retrieved_candidates if c.caregiver_id == cg.id)
        cg_snap_t2 = next(c for c in b_t2.retrieved_candidates if c.caregiver_id == cg.id)

        # Prior visits for t1 counts ONLY sh_past1 (excluding mid & future); t2 counts past1 + mid
        baseline_prior = cg_snap_t1.client_continuity_visits.get(client_row.id, 0)
        assert cg_snap_t2.client_continuity_visits.get(client_row.id, 0) == baseline_prior + 1
        assert all(
            sp.service_region == client_row.service_region for sp in cg_snap_t1.existing_assignments
        )


def test_08_cross_week_adjacent_assignments_sql_travel_isolation(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, _client, ctx = sched_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))

    with Session(engine) as session:
        # Configure directional travel: Eastview -> Westgate requires 60 min; opposite 20 min.
        agency = session.get(Agency, agency_a_id)
        assert agency is not None
        agency.timezone = "America/New_York"
        agency.settings_json = {
            "max_travel_km": 35,
            "region_distances": {
                "Eastview->Westgate": {"distance_km": 24, "travel_minutes": 60},
                "Westgate->Eastview": {"distance_km": 24, "travel_minutes": 20},
                "Westgate->Westgate": {"distance_km": 4, "travel_minutes": 10},
                "Eastview->Eastview": {"distance_km": 4, "travel_minutes": 10},
            },
            "directional_travel_only": True,
            "fail_closed_unknown_travel": True,
        }
        client_row = session.scalar(select(Client).where(Client.agency_id == agency_a_id))
        assert client_row is not None
        cg = Caregiver(
            id=uuid4(),
            agency_id=agency_a_id,
            synthetic_code="CG-CROSSWK-01",
            display_name="Cross Week Travel CG",
            synthetic_phone="+1-555-0188",
            status="active",
            home_region="Westgate",
            max_weekly_minutes=480,
        )
        session.add(cg)
        session.flush()

        # Copy valid credentials from first seeded caregiver
        existing_cg = session.scalar(
            select(Caregiver).where(
                Caregiver.agency_id == agency_a_id,
                Caregiver.id != cg.id,
                Caregiver.status == "active",
            )
        )
        assert existing_cg is not None

        from app.models.credential import Credential

        cred_t0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
        session.add_all(
            [
                Credential(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    caregiver_id=cg.id,
                    credential_type="CPR_FIRST_AID",
                    credential_number_synthetic="SYN-CW-CPR",
                    status="valid",
                    issued_at=cred_t0,
                    expires_at=cred_t0 + timedelta(days=365),
                    verification_source="synthetic_registry",
                ),
                Credential(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    caregiver_id=cg.id,
                    credential_type="BACKGROUND_CHECK",
                    credential_number_synthetic="SYN-CW-BG",
                    status="valid",
                    issued_at=cred_t0,
                    expires_at=cred_t0 + timedelta(days=365),
                    verification_source="synthetic_registry",
                ),
            ]
        )

        # Week 1 Sunday 22:00 - 23:50 EST (2027-02-08 03:00 - 04:50 UTC) in Eastview
        # Note Mon 00:00 EST Week 2 = 2027-02-08 05:00 UTC!
        # Target Week 2 shift = Monday 00:30 - 04:30 EST (05:30 - 09:30 UTC) in Westgate (40m gap)
        sh_sun_w1 = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_row.id,
            external_ref="SH-CW-SUN1",
            start_at=datetime(2027, 2, 8, 3, 0, tzinfo=UTC),
            end_at=datetime(2027, 2, 8, 4, 50, tzinfo=UTC),
            timezone="America/New_York",
            service_region="Eastview",
            status="completed",
            urgency="low",
            required_staff_count=1,
        )
        client_other = Client(
            id=uuid4(),
            agency_id=agency_a_id,
            synthetic_code="CL-CW-02",
            display_name="Cross Week Client 2",
            service_region="Westgate",
            service_address_synthetic="100 Synthetic Way",
            status="active",
        )
        session.add(client_other)
        session.flush()

        sh_mon_w2 = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_other.id,
            external_ref="SH-CW-MON2",
            start_at=datetime(2027, 2, 8, 5, 30, tzinfo=UTC),
            end_at=datetime(2027, 2, 8, 9, 30, tzinfo=UTC),
            timezone="America/New_York",
            service_region="Westgate",
            status="uncovered",
            urgency="high",
            required_staff_count=1,
        )
        # Week 3 Monday 00:15 - 03:15 EST future shift & Week 2 Sunday 22:00 - 23:55 EST (20m gap)
        sh_mon_w3_fut = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_row.id,
            external_ref="SH-CW-MON3-FUT",
            start_at=datetime(2027, 2, 15, 5, 15, tzinfo=UTC),
            end_at=datetime(2027, 2, 15, 8, 15, tzinfo=UTC),
            timezone="America/New_York",
            service_region="Westgate",
            status="assigned",
            urgency="low",
            required_staff_count=1,
        )
        sh_sun_w2_late = Shift(
            id=uuid4(),
            agency_id=agency_a_id,
            client_id=client_other.id,
            external_ref="SH-CW-SUN2-LATE",
            start_at=datetime(2027, 2, 15, 3, 0, tzinfo=UTC),
            end_at=datetime(2027, 2, 15, 4, 55, tzinfo=UTC),
            timezone="America/New_York",
            service_region="Eastview",
            status="uncovered",
            urgency="high",
            required_staff_count=1,
        )
        session.add_all([sh_sun_w1, sh_mon_w2, sh_mon_w3_fut, sh_sun_w2_late])
        session.flush()

        session.add_all(
            [
                ShiftAssignment(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    shift_id=sh_sun_w1.id,
                    caregiver_id=cg.id,
                    status="completed",
                    assignment_start_at=sh_sun_w1.start_at,
                    assignment_end_at=sh_sun_w1.end_at,
                ),
                ShiftAssignment(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    shift_id=sh_mon_w3_fut.id,
                    caregiver_id=cg.id,
                    status="confirmed",
                    assignment_start_at=sh_mon_w3_fut.start_at,
                    assignment_end_at=sh_mon_w3_fut.end_at,
                ),
                CaregiverAvailability(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    caregiver_id=cg.id,
                    start_at=sh_mon_w2.start_at - timedelta(hours=1),
                    end_at=sh_mon_w2.end_at + timedelta(hours=1),
                    availability_status="available",
                ),
                CaregiverAvailability(
                    id=uuid4(),
                    agency_id=agency_a_id,
                    caregiver_id=cg.id,
                    start_at=sh_sun_w2_late.start_at - timedelta(hours=1),
                    end_at=sh_sun_w2_late.end_at + timedelta(hours=1),
                    availability_status="available",
                ),
            ]
        )
        session.commit()

        # Retrieve Mon W2 and Sun W2 late:
        # Both must retrieve their respective out-of-week neighbor (`adjacent_assignments`),
        # reject insufficient travel (40m < 60m & 20m < 60m), and keep W2 existing hours = 0!
        from app.domain.scheduling.compliance import DeterministicComplianceEngine

        comp = DeterministicComplianceEngine()
        batches = CandidateRetrievalEngine(session).retrieve_for_shifts(
            agency_id=agency_a_id,
            shift_ids=[sh_mon_w2.id, sh_sun_w2_late.id],
            include_all_for_audit=False,
        )

        # Case 1: Mon W2 sees prior Sun W1 (Eastview -> Westgate 40m gap < 60m => FAIL)
        snap_m2 = next(
            c for c in batches[sh_mon_w2.id].retrieved_candidates if c.caregiver_id == cg.id
        )
        assert any(
            a.shift_id == sh_sun_w1.id and a.service_region == "Eastview"
            for a in snap_m2.adjacent_assignments
        )
        res_m2 = comp.evaluate_candidate(shift=batches[sh_mon_w2.id].shift, candidate=snap_m2)
        assert res_m2.eligible is False
        assert res_m2.existing_week_minutes == 0  # Sunday W1 not counted in Week 2!
        assert {r.rule_code: r.outcome for r in res_m2.rule_checks}[
            "SEQUENTIAL_TRAVEL_FEASIBILITY"
        ] == "fail"

        # Case 2: Sun W2 sees future Mon W3 (Eastview -> Westgate 20m gap < 60m => FAIL)
        snap_s2 = next(
            c for c in batches[sh_sun_w2_late.id].retrieved_candidates if c.caregiver_id == cg.id
        )
        assert any(
            a.shift_id == sh_mon_w3_fut.id and a.service_region == "Westgate"
            for a in snap_s2.adjacent_assignments
        )
        res_s2 = comp.evaluate_candidate(shift=batches[sh_sun_w2_late.id].shift, candidate=snap_s2)
        assert res_s2.eligible is False
        assert res_s2.existing_week_minutes == 0
        assert {r.rule_code: r.outcome for r in res_s2.rule_checks}[
            "SEQUENTIAL_TRAVEL_FEASIBILITY"
        ] == "fail"

        # Case 3: Update Eastview->Westgate travel time to 30m:
        # Mon W2 (40m >= 30m) PASSES with existing_week_minutes == 0,
        # Sun W2 late (20m < 30m) still FAILS!
        agency.settings_json = {
            **agency.settings_json,
            "region_distances": {
                **agency.settings_json["region_distances"],
                "Eastview->Westgate": {"distance_km": 18, "travel_minutes": 30},
            },
        }
        session.commit()

        batches_ok = CandidateRetrievalEngine(session).retrieve_for_shifts(
            agency_id=agency_a_id,
            shift_ids=[sh_mon_w2.id, sh_sun_w2_late.id],
            include_all_for_audit=False,
        )
        snap_m2_ok = next(
            c for c in batches_ok[sh_mon_w2.id].retrieved_candidates if c.caregiver_id == cg.id
        )
        res_m2_ok = comp.evaluate_candidate(
            shift=batches_ok[sh_mon_w2.id].shift, candidate=snap_m2_ok
        )
        assert res_m2_ok.eligible is True
        assert res_m2_ok.existing_week_minutes == 0
        assert res_m2_ok.projected_week_minutes == 240

        snap_s2_still_fail = next(
            c for c in batches_ok[sh_sun_w2_late.id].retrieved_candidates if c.caregiver_id == cg.id
        )
        assert (
            comp.evaluate_candidate(
                shift=batches_ok[sh_sun_w2_late.id].shift, candidate=snap_s2_still_fail
            ).eligible
            is False
        )


def test_09_scheduling_policy_fingerprint_invalidation_and_concurrency(
    sched_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, client, ctx = sched_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    shift_a_id = UUID(str(ctx["open_shift_a_id"]))
    admin_headers = _login_bearer(
        client, "sched.admin.a@northstar.synthetic", "SchedAdminPass#2026"
    )

    # 1) Create fresh active recommendation recording non-empty scheduling_policy_fingerprint
    with Session(engine) as session:
        rec = SchedulingService(session).generate_shift_recommendation(
            agency_id=agency_a_id,
            shift_id=shift_a_id,
            actor_id="admin:fp-baseline",
            persist=True,
        )
        assert rec.id is not None
        assert len(rec.scheduling_policy_fingerprint) == 64
        rec_id = rec.id

    # 2) Updating agency settings via PATCH /agencies/me supersedes active proposals
    patch_resp = client.patch(
        "/api/v1/agencies/me",
        headers=admin_headers,
        json={"settings_json": {"max_travel_km": 25, "min_transfer_buffer_minutes": 10}},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    with Session(engine) as session:
        rec_row = session.get(SchedulingRecommendation, rec_id)
        assert rec_row is not None
        assert rec_row.status == "superseded"

    # 3) Concurrent agency policy change between retrieval and persistence -> 409 ConflictError
    def _mutate_agency_policy_mid_flight(_sids: list[UUID]) -> None:
        with Session(engine) as other:
            OperationalService(other).update_my_agency(
                agency_a_id,
                AgencyUpdate(
                    settings_json={
                        "max_travel_km": 20,
                        "min_transfer_buffer_minutes": 15,
                        "soft_overtime_threshold_minutes": 1900,
                    }
                ),
            )

    with Session(engine) as session:
        with pytest.raises(ConflictError, match="Scheduling policy"):
            SchedulingService(session).generate_shift_recommendation(
                agency_id=agency_a_id,
                shift_id=shift_a_id,
                actor_id="admin:stale-policy",
                persist=True,
                before_persist_hook=_mutate_agency_policy_mid_flight,
            )
