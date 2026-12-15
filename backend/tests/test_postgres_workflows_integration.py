"""PostgreSQL integration tests for Milestone 4 LangGraph workflows & PostgresSaver checkpoints."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cli.bootstrap_admin import bootstrap_admin_from_env
from app.infrastructure.config import Settings, get_settings
from app.infrastructure.db import dispose_cached_engines, normalize_psycopg_url, requires_ssl
from app.llm.gateway import LLMGateway
from app.llm.schemas import LLMRequest, LLMResponse
from app.main import create_app
from app.models.agency import Agency
from app.models.availability import CaregiverAvailability
from app.models.caregiver import Caregiver
from app.models.client import Client
from app.models.credential import Credential
from app.models.scheduling import SchedulingRecommendation
from app.models.shift import Shift, ShiftAssignment
from app.models.workflow import (
    WorkflowEvent,
    WorkflowOutbox,
    WorkflowRun,
    WorkflowTask,
)
from app.orchestration.checkpointer import (
    open_postgres_checkpointer,
    reset_checkpointer_setup_cache,
)
from app.services.cancellation_service import CancellationService
from app.services.rate_limit import get_login_rate_limiter
from app.services.workflow_service import WorkflowService
from app.simulation.seed import run_seed

pytestmark = pytest.mark.postgres

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ALEMBIC_INI = _REPO_ROOT / "backend" / "alembic.ini"
_WF_TEST_DB = "careops_ai_wf_test"
_TEST_JWT_SECRET = "test-only-wf-integration-secret-32chars"  # noqa: S105


def _resolve_wf_test_db_urls() -> tuple[str, str]:
    raw_url = os.getenv("TEST_DATABASE_URL") or get_settings().database_url.get_secret_value()
    normalized = normalize_psycopg_url(raw_url)
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").lower()
    if requires_ssl(normalized) or "neon.tech" in host:
        pytest.skip("Refusing to run destructive test DB recreation against Neon/SSL database")
    if host not in {"localhost", "127.0.0.1", "postgres"}:
        pytest.skip(f"Refusing to run destructive test DB recreation on non-local host '{host}'")

    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_db_url = urlunparse(parsed._replace(path=f"/{_WF_TEST_DB}"))
    return admin_url, test_db_url


@pytest.fixture(scope="module")
def wf_test_env() -> Iterator[tuple[Engine, Settings, TestClient, dict[str, object]]]:
    """Create empty `careops_ai_wf_test`, test 0007<->0009 migrations, and seed small profile."""
    admin_url, test_db_url = _resolve_wf_test_db_urls()
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": _WF_TEST_DB},
            )
            conn.execute(text("DROP DATABASE IF EXISTS careops_ai_wf_test"))
            conn.execute(text("CREATE DATABASE careops_ai_wf_test"))
    except Exception as exc:
        admin_engine.dispose()
        pytest.skip(
            f"Local PostgreSQL unavailable for workflow integration tests: {type(exc).__name__}"
        )

    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", test_db_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0008")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0007")
    command.upgrade(cfg, "head")

    reset_checkpointer_setup_cache()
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
        llm_provider="fake",
        llm_fallback_enabled=False,
        llm_allow_paid_usage=False,
    )
    engine = create_engine(test_db_url)
    app = create_app(test_settings)
    client = TestClient(app)

    with Session(engine) as session:
        agencies = session.scalars(select(Agency).order_by(Agency.slug.asc())).all()
        assert len(agencies) >= 2
        agency_a, agency_b = agencies[0], agencies[1]

    ctx: dict[str, object] = {
        "db_url": test_db_url,
        "agency_a_id": agency_a.id,
        "agency_a_slug": agency_a.slug,
        "agency_b_id": agency_b.id,
        "agency_b_slug": agency_b.slug,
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
                {"db_name": _WF_TEST_DB},
            )
            conn.execute(text("DROP DATABASE IF EXISTS careops_ai_wf_test"))
        admin_engine.dispose()


def _login_bearer(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password, "delivery_mode": "bearer"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_isolated_shift_fixture(
    *,
    engine: Engine,
    agency_id: UUID,
    code_prefix: str,
    offset_days: int,
    with_eligible_replacement: bool = True,
) -> dict[str, UUID]:
    """Insert an assigned shift + optional eligible backup caregiver within `agency_id`."""
    anchor = datetime(2027, 4, 1, 13, 0, tzinfo=UTC) + timedelta(days=offset_days)
    with Session(engine) as session:
        agency = session.get(Agency, agency_id)
        assert agency is not None
        region_distances = dict(agency.settings_json.get("region_distances", {}))
        region_distances["North->North"] = {"distance_km": 4, "travel_minutes": 10}
        agency.settings_json = {
            **agency.settings_json,
            "max_travel_km": 40,
            "region_distances": region_distances,
        }

        client_row = Client(
            id=uuid4(),
            agency_id=agency_id,
            synthetic_code=f"CL-{code_prefix}",
            display_name=f"Client {code_prefix}",
            service_region="North",
            service_address_synthetic="100 Recovery Lane",
            status="active",
        )
        cg_assigned = Caregiver(
            id=uuid4(),
            agency_id=agency_id,
            synthetic_code=f"CG-A-{code_prefix}",
            display_name=f"Assigned CG {code_prefix}",
            synthetic_phone="+1-555-0201",
            status="active",
            home_region="North",
            max_weekly_minutes=2400,
        )
        session.add_all([client_row, cg_assigned])
        session.flush()

        cg_backup: Caregiver | None = None
        if with_eligible_replacement:
            cg_backup = Caregiver(
                id=uuid4(),
                agency_id=agency_id,
                synthetic_code=f"CG-B-{code_prefix}",
                display_name=f"Backup CG {code_prefix}",
                synthetic_phone="+1-555-0202",
                status="active",
                home_region="North",
                max_weekly_minutes=2400,
            )
            session.add(cg_backup)
            session.flush()
            session.add_all(
                [
                    Credential(
                        id=uuid4(),
                        agency_id=agency_id,
                        caregiver_id=cg_backup.id,
                        credential_type=ctype,
                        credential_number_synthetic=f"SYN-{code_prefix}-{ctype}",
                        status="valid",
                        issued_at=anchor - timedelta(days=30),
                        expires_at=anchor + timedelta(days=180),
                        verification_source="synthetic_registry",
                    )
                    for ctype in ("CPR_FIRST_AID", "BACKGROUND_CHECK")
                ]
            )
            session.add(
                CaregiverAvailability(
                    id=uuid4(),
                    agency_id=agency_id,
                    caregiver_id=cg_backup.id,
                    start_at=anchor - timedelta(hours=1),
                    end_at=anchor + timedelta(hours=6),
                    availability_status="available",
                )
            )

        shift = Shift(
            id=uuid4(),
            agency_id=agency_id,
            client_id=client_row.id,
            external_ref=f"SH-{code_prefix}",
            start_at=anchor,
            end_at=anchor + timedelta(hours=4),
            timezone="America/New_York",
            service_region="North",
            status="assigned",
            urgency="high",
            required_staff_count=1,
        )
        session.add(shift)
        session.flush()
        session.add(
            ShiftAssignment(
                id=uuid4(),
                agency_id=agency_id,
                shift_id=shift.id,
                caregiver_id=cg_assigned.id,
                status="confirmed",
                assignment_start_at=shift.start_at,
                assignment_end_at=shift.end_at,
            )
        )
        out: dict[str, UUID] = {
            "shift_id": shift.id,
            "assigned_cg_id": cg_assigned.id,
        }
        if cg_backup is not None:
            out["backup_cg_id"] = cg_backup.id
        session.commit()
        return out


def test_01_cancellation_triggers_langgraph_proposal_postgres_checkpoint_and_replay(
    wf_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _settings, client, ctx = wf_test_env
    db_url = str(ctx["db_url"])
    agency_a_id = UUID(str(ctx["agency_a_id"]))

    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "wf.admin.a@northstar.synthetic")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "WfAdminPass#2026")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_NAME", "Workflow Admin A")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_SLUG", str(ctx["agency_a_slug"]))
    bootstrap_admin_from_env(database_url=db_url)

    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "wf.admin.b@harbor.synthetic")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "WfAdminPassB#2026")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_NAME", "Workflow Admin B")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_AGENCY_SLUG", str(ctx["agency_b_slug"]))
    bootstrap_admin_from_env(database_url=db_url)

    admin_a_headers = _login_bearer(client, "wf.admin.a@northstar.synthetic", "WfAdminPass#2026")
    assert (
        client.post(
            "/api/v1/users",
            headers=admin_a_headers,
            json={
                "email": "wf.coord.a@northstar.synthetic",
                "display_name": "Workflow Coordinator A",
                "role": "coordinator",
                "password": "WfCoordPass#2026",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/users",
            headers=admin_a_headers,
            json={
                "email": "wf.research.a@northstar.synthetic",
                "display_name": "Workflow Researcher A",
                "role": "researcher",
                "password": "WfResearchPass#2026",
            },
        ).status_code
        == 201
    )
    coord_headers = _login_bearer(client, "wf.coord.a@northstar.synthetic", "WfCoordPass#2026")

    fx = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M4-HAPPY",
        offset_days=1,
        with_eligible_replacement=True,
    )
    shift_id = fx["shift_id"]
    assigned_cg_id = fx["assigned_cg_id"]

    with Session(engine) as session:
        pre_confirm_cnt = int(
            session.scalar(
                select(func.count())
                .select_from(ShiftAssignment)
                .where(ShiftAssignment.shift_id == shift_id, ShiftAssignment.status == "confirmed")
            )
            or 0
        )
        assert pre_confirm_cnt == 1

    # 1) Caregiver cancellation automatically produces proposal + persistent LangGraph trace!
    cancel_resp = client.post(
        f"/api/v1/shifts/{shift_id}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m4-cancel-001"},
        json={"caregiver_id": str(assigned_cg_id), "reason": "sudden_illness"},
    )
    assert cancel_resp.status_code == 200, cancel_resp.text
    c_body = cancel_resp.json()
    assert c_body["shift_status"] == "uncovered"
    assert c_body["workflow_id"] is not None
    assert c_body["workflow_status"] == "proposal_ready"
    assert c_body["recommendation_id"] is not None
    wf_id = c_body["workflow_id"]
    rec_id = UUID(c_body["recommendation_id"])

    # Verify NO ShiftAssignment was auto-created/confirmed!
    with Session(engine) as session:
        post_confirm_cnt = int(
            session.scalar(
                select(func.count())
                .select_from(ShiftAssignment)
                .where(ShiftAssignment.shift_id == shift_id, ShiftAssignment.status == "confirmed")
            )
            or 0
        )
        assert post_confirm_cnt == 0
        rec = session.get(SchedulingRecommendation, rec_id)
        assert rec is not None
        assert rec.status == "proposed"
        assert rec.filled_slots == 1

    # 2) Inspect full workflow trace & real PostgresSaver checkpoints
    trace_resp = client.get(f"/api/v1/workflows/{wf_id}/trace", headers=coord_headers)
    assert trace_resp.status_code == 200, trace_resp.text
    t_body = trace_resp.json()
    assert t_body["workflow"]["status"] == "proposal_ready"
    assert [t["node_name"] for t in t_body["tasks"]] == [
        "shift_monitor",
        "caregiver_matching",
        "compliance",
        "scheduling_optimizer",
    ]
    assert len(t_body["agent_executions"]) == 4
    assert all(len(ex["input_hash"]) == 64 for ex in t_body["agent_executions"])
    assert [ev["sequence_no"] for ev in t_body["events"]] == [1, 2, 3, 4, 5]
    assert t_body["checkpoint"]["backend"] == "postgres"
    assert t_body["checkpoint"]["persisted"] is True
    assert t_body["checkpoint"]["checkpoint_count"] >= 4
    assert t_body["checkpoint"]["latest_checkpoint_id"] is not None

    # Verify checkpoints table actually holds persisted rows in PostgreSQL
    with Session(engine) as session:
        cp_cnt = int(
            session.scalar(
                text("SELECT COUNT(*) FROM checkpoints WHERE thread_id = :tid"),
                {"tid": t_body["workflow"]["thread_id"]},
            )
            or 0
        )
        assert cp_cnt >= 4

    # 3) Idempotent cancellation replay returns same workflow_id with 0 duplicate workflows!
    replay_resp = client.post(
        f"/api/v1/shifts/{shift_id}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m4-cancel-001"},
        json={"caregiver_id": str(assigned_cg_id), "reason": "sudden_illness"},
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["idempotent_replay"] is True
    assert replay_resp.json()["workflow_id"] == wf_id
    with Session(engine) as session:
        wf_cnt = int(
            session.scalar(
                select(func.count())
                .select_from(WorkflowRun)
                .where(WorkflowRun.shift_id == shift_id)
            )
            or 0
        )
        assert wf_cnt == 1


def test_02_entire_shift_cancellation_routes_to_no_recovery_needed(
    wf_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, client, ctx = wf_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    coord_headers = _login_bearer(client, "wf.coord.a@northstar.synthetic", "WfCoordPass#2026")

    fx = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M4-ENTIRE",
        offset_days=3,
        with_eligible_replacement=True,
    )
    cancel_resp = client.post(
        f"/api/v1/shifts/{fx['shift_id']}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m4-entire-001"},
        json={"reason": "client_hospitalized", "cancel_entire_shift": True},
    )
    assert cancel_resp.status_code == 200, cancel_resp.text
    c_body = cancel_resp.json()
    assert c_body["shift_status"] == "cancelled"
    assert c_body["workflow_status"] == "no_recovery_needed"
    assert c_body["recommendation_id"] is None

    trace = client.get(
        f"/api/v1/workflows/{c_body['workflow_id']}/trace", headers=coord_headers
    ).json()
    assert [t["node_name"] for t in trace["tasks"]] == ["shift_monitor"]
    assert trace["checkpoint"]["persisted"] is True


def test_03_infeasible_shift_produces_explainable_proposal_and_no_candidates_state(
    wf_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, _settings, client, ctx = wf_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    coord_headers = _login_bearer(client, "wf.coord.a@northstar.synthetic", "WfCoordPass#2026")

    fx = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M4-NOCAND",
        offset_days=6,
        with_eligible_replacement=False,
    )
    # Require custom credential not held by any active caregiver on that day
    req_resp = client.post(
        f"/api/v1/shifts/{fx['shift_id']}/credential-requirements",
        headers=coord_headers,
        json={"credential_type": "VENTILATOR_CERT", "is_mandatory": True},
    )
    assert req_resp.status_code == 201

    cancel_resp = client.post(
        f"/api/v1/shifts/{fx['shift_id']}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m4-nocand-001"},
        json={"caregiver_id": str(fx["assigned_cg_id"]), "reason": "transport_issue"},
    )
    assert cancel_resp.status_code == 200, cancel_resp.text
    c_body = cancel_resp.json()
    assert c_body["workflow_status"] == "no_candidates"
    assert c_body["recommendation_id"] is not None

    with Session(engine) as session:
        rec = session.get(SchedulingRecommendation, UUID(c_body["recommendation_id"]))
        assert rec is not None
        assert rec.status == "infeasible"
        assert rec.filled_slots == 0
        assert rec.infeasibility_reason


def test_04_checkpoint_interruption_resume_rbac_and_cross_agency_isolation(
    wf_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, settings, client, ctx = wf_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    coord_headers = _login_bearer(client, "wf.coord.a@northstar.synthetic", "WfCoordPass#2026")
    res_headers = _login_bearer(client, "wf.research.a@northstar.synthetic", "WfResearchPass#2026")
    admin_b_headers = _login_bearer(client, "wf.admin.b@harbor.synthetic", "WfAdminPassB#2026")

    fx = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M4-RESUME",
        offset_days=9,
        with_eligible_replacement=True,
    )
    shift_id = fx["shift_id"]

    # Record cancellation WITHOUT auto-triggering workflow, then simulate mid-graph crash & resume!
    cancel_resp = client.post(
        f"/api/v1/shifts/{shift_id}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m4-resume-cancel"},
        json={
            "caregiver_id": str(fx["assigned_cg_id"]),
            "reason": "family_emergency",
            "trigger_recovery": False,
        },
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["workflow_id"] is None

    def _crash_at_compliance(node_name: str, _state: object) -> None:
        if node_name == "compliance":
            raise RuntimeError("Simulated worker crash right before compliance node")

    with Session(engine) as session:
        svc = WorkflowService(session, settings=settings)
        with pytest.raises(RuntimeError, match="Simulated worker crash"):
            svc.start_shift_recovery(
                agency_id=agency_a_id,
                shift_id=shift_id,
                actor_id="coord:resume-test",
                idempotency_key="m4-explicit-resume-key",
                use_llm_monitor=True,
                before_node_hook=_crash_at_compliance,
            )

        wf_interrupted = session.scalar(
            select(WorkflowRun).where(
                WorkflowRun.agency_id == agency_a_id,
                WorkflowRun.shift_id == shift_id,
            )
        )
        assert wf_interrupted is not None
        assert wf_interrupted.status == "failed_retryable"
        wf_id = wf_interrupted.id

    # Resume cleanly from PostgreSQL PostgresSaver checkpoint via controlled /resume endpoint!
    resumed_resp = client.post(f"/api/v1/workflows/{wf_id}/resume", headers=coord_headers)
    assert resumed_resp.status_code == 200, resumed_resp.text
    resumed = resumed_resp.json()
    assert resumed["workflow"]["status"] == "proposal_ready"
    assert resumed["workflow"]["recommendation_id"] is not None
    assert [(t["node_name"], t["attempt_count"], t["status"]) for t in resumed["tasks"]] == [
        ("shift_monitor", 1, "completed"),
        ("caregiver_matching", 1, "completed"),
        ("compliance", 1, "failed"),
        ("compliance", 2, "completed"),
        ("scheduling_optimizer", 1, "completed"),
    ]
    assert resumed["tasks"][2]["error_code"] == "RuntimeError"
    assert resumed["checkpoint"]["persisted"] is True

    # Terminal workflow rejects /resume cleanly with 409 CONFLICT
    assert (
        client.post(f"/api/v1/workflows/{wf_id}/resume", headers=coord_headers).status_code == 409
    )

    # RBAC: Researcher can read workflows/traces/events/agents, but CANNOT start or resume (403)
    assert (
        client.post(
            f"/api/v1/workflows/{wf_id}/resume",
            headers=res_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/workflows/shift-recovery",
            headers=res_headers,
            json={"shift_id": str(shift_id)},
        ).status_code
        == 403
    )
    wf_list = client.get(f"/api/v1/workflows?shift_id={shift_id}", headers=res_headers)
    assert wf_list.status_code == 200
    assert wf_list.json()["pagination"]["total"] == 1
    assert client.get(f"/api/v1/workflows/{wf_id}", headers=res_headers).status_code == 200
    assert client.get(f"/api/v1/workflows/{wf_id}/trace", headers=res_headers).status_code == 200
    assert client.get(f"/api/v1/workflows/{wf_id}/events", headers=res_headers).status_code == 200
    assert client.get("/api/v1/agents", headers=res_headers).status_code == 200
    agent_execs = client.get("/api/v1/agents/shift_monitor/executions", headers=res_headers)
    assert agent_execs.status_code == 200
    assert agent_execs.json()["pagination"]["total"] >= 1
    assert (
        client.get("/api/v1/agents/unknown_agent/executions", headers=res_headers).status_code
        == 404
    )

    # Cross-agency isolation: Agency B sees 404 on workflows/traces/resume & 0 Agency A execs
    assert client.get(f"/api/v1/workflows/{wf_id}", headers=admin_b_headers).status_code == 404
    assert (
        client.post(f"/api/v1/workflows/{wf_id}/resume", headers=admin_b_headers).status_code == 404
    )
    assert (
        client.get(f"/api/v1/workflows/{wf_id}/trace", headers=admin_b_headers).status_code == 404
    )
    assert (
        client.get(f"/api/v1/workflows/{wf_id}/events", headers=admin_b_headers).status_code == 404
    )
    b_execs = client.get("/api/v1/agents/shift_monitor/executions", headers=admin_b_headers)
    assert b_execs.status_code == 200
    assert b_execs.json()["pagination"]["total"] == 0


def test_05_outbox_replay_when_workflow_missing_or_failed_and_concurrent_resume_serialization(
    wf_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    engine, settings, client, ctx = wf_test_env
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    agency_b_id = UUID(str(ctx["agency_b_id"]))
    coord_headers = _login_bearer(client, "wf.coord.a@northstar.synthetic", "WfCoordPass#2026")

    # Part A: CancellationService commits ShiftEvent + WorkflowOutbox BEFORE workflow exists.
    fx_a = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M41-OUTBOX",
        offset_days=12,
        with_eligible_replacement=True,
    )
    with Session(engine) as session:
        outcome = CancellationService(session).cancel_shift(
            agency_id=agency_a_id,
            shift_id=fx_a["shift_id"],
            actor_id="coord:crash-before-wf",
            idempotency_key="m41-crash-after-cancel-commit",
            caregiver_id=fx_a["assigned_cg_id"],
            reason="transport_issue",
            trigger_recovery=True,
        )
        event_id = UUID(str(outcome.event["id"]))
        outbox = session.scalar(
            select(WorkflowOutbox).where(WorkflowOutbox.trigger_event_id == event_id)
        )
        assert outbox is not None
        assert outbox.status == "pending"
        assert outbox.workflow_id is None

    # Idempotent replay creates the missing workflow cleanly via outbox!
    replay_resp = client.post(
        f"/api/v1/shifts/{fx_a['shift_id']}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m41-crash-after-cancel-commit"},
        json={"caregiver_id": str(fx_a["assigned_cg_id"]), "reason": "transport_issue"},
    )
    assert replay_resp.status_code == 200, replay_resp.text
    r_body = replay_resp.json()
    assert r_body["idempotent_replay"] is True
    assert r_body["workflow_id"] is not None
    assert r_body["workflow_status"] == "proposal_ready"
    assert r_body["recommendation_id"] is not None
    wf_a_id = UUID(r_body["workflow_id"])

    # Replay again when already terminal -> returns exact workflow with 0 duplicates
    replay2 = client.post(
        f"/api/v1/shifts/{fx_a['shift_id']}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m41-crash-after-cancel-commit"},
        json={"caregiver_id": str(fx_a["assigned_cg_id"]), "reason": "transport_issue"},
    )
    assert replay2.status_code == 200
    assert replay2.json()["workflow_id"] == str(wf_a_id)

    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(WorkflowRun)
                .where(WorkflowRun.trigger_event_id == event_id)
            )
            == 1
        )
        outbox_done = session.scalar(
            select(WorkflowOutbox).where(WorkflowOutbox.trigger_event_id == event_id)
        )
        assert outbox_done is not None
        assert outbox_done.status == "completed"
        assert outbox_done.workflow_id == wf_a_id

        # Composite tenant integrity at DB level: cross-agency trigger_event_id rejected!
        with pytest.raises(IntegrityError):
            session.add(
                WorkflowRun(
                    agency_id=agency_b_id,
                    shift_id=fx_a["shift_id"],
                    trigger_event_id=event_id,
                    workflow_type="shift_recovery",
                    status="received",
                    current_node="received",
                    thread_id=f"cross-tenant-{uuid4()}",
                    initiated_by="test",
                )
            )
            session.flush()
        session.rollback()

    # Part B: Failed workflow + stranded 'running' task recovers on replay AND concurrent /resume
    fx_b = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M41-FAIL-REPLAY",
        offset_days=15,
        with_eligible_replacement=True,
    )
    cancel_b = client.post(
        f"/api/v1/shifts/{fx_b['shift_id']}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m41-fail-replay-key"},
        json={
            "caregiver_id": str(fx_b["assigned_cg_id"]),
            "reason": "family_emergency",
            "trigger_recovery": False,
        },
    )
    assert cancel_b.status_code == 200

    with Session(engine) as session:

        def _fail_comp(node_name: str, _s: object) -> None:
            if node_name == "compliance":
                raise RuntimeError("Worker interrupted during compliance")

        with pytest.raises(RuntimeError):
            WorkflowService(session, settings=settings).start_shift_recovery(
                agency_id=agency_a_id,
                shift_id=fx_b["shift_id"],
                actor_id="coord:fail-b",
                idempotency_key="m41-fail-replay-key-wf",
                before_node_hook=_fail_comp,
            )
        wf_b = session.scalar(select(WorkflowRun).where(WorkflowRun.shift_id == fx_b["shift_id"]))
        assert wf_b is not None
        assert wf_b.status == "failed_retryable"
        wf_b_id = wf_b.id

    # Concurrent /resume calls: 1 acquires exclusive lock & completes; competitor gets 409!
    inside_hook = Event()
    release_hook = Event()

    def _hold_lock_at_compliance(node_name: str, _s: object) -> None:
        if node_name == "compliance":
            inside_hook.set()
            assert release_hook.wait(timeout=10)

    def _worker_a() -> str:
        with Session(engine) as s:
            res = WorkflowService(s, settings=settings).resume_workflow(
                agency_id=agency_a_id,
                workflow_id=wf_b_id,
                actor_id="coord:worker-a",
                before_node_hook=_hold_lock_at_compliance,
            )
            return res.workflow.status

    def _worker_b() -> int:
        assert inside_hook.wait(timeout=10)
        try:
            resp = client.post(f"/api/v1/workflows/{wf_b_id}/resume", headers=coord_headers)
            return resp.status_code
        finally:
            release_hook.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(_worker_a)
        fb = pool.submit(_worker_b)
        status_a = fa.result(timeout=20)
        code_b = fb.result(timeout=20)

    assert status_a == "proposal_ready"
    assert code_b == 409

    # Part C: Idempotent cancellation replay resumes workflow with stranded 'running' task.
    fx_c = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M41-STRANDED",
        offset_days=16,
        with_eligible_replacement=True,
    )
    with Session(engine) as session:
        c_out = CancellationService(session).cancel_shift(
            agency_id=agency_a_id,
            shift_id=fx_c["shift_id"],
            actor_id="coord:stranded-cancel",
            idempotency_key="m41-stranded-cancel-key",
            caregiver_id=fx_c["assigned_cg_id"],
            reason="caregiver_illness",
            trigger_recovery=True,
        )
        c_ev_id = UUID(str(c_out.event["id"]))
        with pytest.raises(RuntimeError):
            WorkflowService(session, settings=settings).process_cancellation_recovery(
                agency_id=agency_a_id,
                shift_id=fx_c["shift_id"],
                event_id=c_ev_id,
                actor_id="coord:stranded-cancel",
                before_node_hook=lambda n, _s: (
                    (_ for _ in ()).throw(RuntimeError("crash")) if n == "compliance" else None
                ),
            )
        wf_c = session.scalar(select(WorkflowRun).where(WorkflowRun.trigger_event_id == c_ev_id))
        assert wf_c is not None
        wf_c_id = wf_c.id
        # Simulate SIGKILL having left the compliance attempt stranded in 'running'
        t_comp = session.scalar(
            select(WorkflowTask).where(
                WorkflowTask.workflow_id == wf_c_id,
                WorkflowTask.node_name == "compliance",
            )
        )
        assert t_comp is not None
        t_comp.status = "running"
        t_comp.completed_at = None
        session.commit()

    replay_c = client.post(
        f"/api/v1/shifts/{fx_c['shift_id']}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m41-stranded-cancel-key"},
        json={"caregiver_id": str(fx_c["assigned_cg_id"]), "reason": "caregiver_illness"},
    )
    assert replay_c.status_code == 200, replay_c.text
    assert replay_c.json()["idempotent_replay"] is True
    assert replay_c.json()["workflow_id"] == str(wf_c_id)
    assert replay_c.json()["workflow_status"] == "proposal_ready"

    with Session(engine) as session:
        c_tasks = list(
            session.scalars(
                select(WorkflowTask)
                .where(WorkflowTask.workflow_id == wf_c_id)
                .order_by(WorkflowTask.started_at.asc())
            ).all()
        )
        assert not any(t.status == "running" for t in c_tasks)
        comp_tasks = [t for t in c_tasks if t.node_name == "compliance"]
        assert [(t.attempt_count, t.status) for t in comp_tasks] == [
            (1, "failed"),
            (2, "completed"),
        ]


class _FailingPutPostgresSaver(BaseCheckpointSaver[str]):
    """Delegates to real PostgresSaver but raises on put() for a target committed node."""

    def __init__(
        self,
        inner: BaseCheckpointSaver[str],
        *,
        fail_node: str,
        fail_on: str = "put_writes",
    ) -> None:
        super().__init__(serde=inner.serde)
        self._inner = inner
        self._fail_node = fail_node
        self._fail_on = fail_on
        self.failed_once = False

    def get_tuple(self, config: Any) -> Any:
        return self._inner.get_tuple(config)

    def list(self, config: Any, **kwargs: Any) -> Any:
        return self._inner.list(config, **kwargs)

    def put_writes(self, config: Any, writes: Any, task_id: str, task_path: str = "") -> None:
        if self._fail_on == "put_writes" and not self.failed_once:
            if any(
                isinstance(pair, tuple)
                and len(pair) >= 2
                and pair[0] == "current_node"
                and pair[1] == self._fail_node
                for pair in writes
            ):
                self.failed_once = True
                raise RuntimeError(
                    f"Simulated checkpoint failure after DB commit on {self._fail_node}"
                )
        self._inner.put_writes(config, writes, task_id, task_path=task_path)

    def get_next_version(self, current: Any, channel: Any) -> Any:
        return self._inner.get_next_version(current, channel)

    def put(
        self,
        config: Any,
        checkpoint: Any,
        metadata: Any,
        new_versions: Any,
    ) -> Any:
        writes = metadata.get("writes") if isinstance(metadata, dict) else None
        chan_vals = checkpoint.get("channel_values") if isinstance(checkpoint, dict) else None
        curr_node = chan_vals.get("current_node") if isinstance(chan_vals, dict) else None
        matched = (isinstance(writes, dict) and self._fail_node in writes) or (
            curr_node == self._fail_node
        )
        if self._fail_on == "put" and matched and not self.failed_once:
            self.failed_once = True
            raise RuntimeError(f"Simulated checkpoint failure after DB commit on {self._fail_node}")
        return self._inner.put(config, checkpoint, metadata, new_versions)


def test_06_checkpoint_failure_after_node_commit_and_idempotent_replay(
    wf_test_env: tuple[Engine, Settings, TestClient, dict[str, object]],
) -> None:
    """Exercise REAL PostgresSaver checkpoint failure AFTER node DB commit + clean resume."""
    engine, settings, client, ctx = wf_test_env
    db_url = str(ctx["db_url"])
    agency_a_id = UUID(str(ctx["agency_a_id"]))
    coord_headers = _login_bearer(client, "wf.coord.a@northstar.synthetic", "WfCoordPass#2026")

    # Part A: Optimizer node commits proposal + completed task, then checkpointer.put() fails!
    fx_opt = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M41-CP-OPT",
        offset_days=18,
        with_eligible_replacement=True,
    )
    cancel_opt = client.post(
        f"/api/v1/shifts/{fx_opt['shift_id']}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m41-cp-opt-cancel"},
        json={
            "caregiver_id": str(fx_opt["assigned_cg_id"]),
            "reason": "caregiver_illness",
            "trigger_recovery": False,
        },
    )
    assert cancel_opt.status_code == 200

    with open_postgres_checkpointer(database_url=db_url, setup=True) as real_saver:
        failing_saver = _FailingPutPostgresSaver(real_saver, fail_node="scheduling_optimizer")
        with Session(engine) as session:
            with pytest.raises(RuntimeError, match="Simulated checkpoint failure"):
                WorkflowService(
                    session,
                    settings=settings,
                    checkpointer=failing_saver,
                ).start_shift_recovery(
                    agency_id=agency_a_id,
                    shift_id=fx_opt["shift_id"],
                    actor_id="coord:cp-opt",
                    idempotency_key="m41-cp-opt-wf",
                )

        assert failing_saver.failed_once is True

    with Session(engine) as session:
        wf_row = session.scalar(
            select(WorkflowRun).where(WorkflowRun.shift_id == fx_opt["shift_id"])
        )
        assert wf_row is not None
        assert wf_row.status == "failed_retryable"
        wf_opt_id = wf_row.id

        # DB already committed 1 recommendation + completed optimizer task BEFORE checkpoint failed!
        recs_before = list(
            session.scalars(
                select(SchedulingRecommendation).where(
                    SchedulingRecommendation.shift_id == fx_opt["shift_id"]
                )
            ).all()
        )
        assert len(recs_before) == 1
        rec_id_before = recs_before[0].id
        opt_task_before = session.scalar(
            select(WorkflowTask).where(
                WorkflowTask.workflow_id == wf_opt_id,
                WorkflowTask.node_name == "scheduling_optimizer",
                WorkflowTask.status == "completed",
            )
        )
        assert opt_task_before is not None

    # Resume using real PostgreSQL checkpoint (last checkpoint was compliance -> replays optimizer)
    resume_opt = client.post(f"/api/v1/workflows/{wf_opt_id}/resume", headers=coord_headers)
    assert resume_opt.status_code == 200, resume_opt.text
    res_body = resume_opt.json()
    assert res_body["workflow"]["id"] == str(wf_opt_id)
    assert res_body["workflow"]["status"] == "proposal_ready"
    assert res_body["workflow"]["recommendation_id"] == str(rec_id_before)
    assert len(res_body["tasks"]) == 4
    assert all(t["status"] == "completed" for t in res_body["tasks"])
    assert len(res_body["agent_executions"]) == 4

    with Session(engine) as session:
        # Exactly ONE SchedulingRecommendation, NOT superseded or duplicated!
        recs_after = list(
            session.scalars(
                select(SchedulingRecommendation).where(
                    SchedulingRecommendation.shift_id == fx_opt["shift_id"]
                )
            ).all()
        )
        assert len(recs_after) == 1
        assert recs_after[0].id == rec_id_before
        assert recs_after[0].status == "proposed"

        # No duplicate node_completed events for scheduling_optimizer
        opt_events = list(
            session.scalars(
                select(WorkflowEvent).where(
                    WorkflowEvent.workflow_id == wf_opt_id,
                    WorkflowEvent.event_type == "node_completed",
                    WorkflowEvent.node_name == "scheduling_optimizer",
                )
            ).all()
        )
        assert len(opt_events) == 1

        # Zero ShiftAssignment rows auto-confirmed!
        confirmed_cnt = int(
            session.scalar(
                select(func.count())
                .select_from(ShiftAssignment)
                .where(
                    ShiftAssignment.shift_id == fx_opt["shift_id"],
                    ShiftAssignment.status == "confirmed",
                )
            )
            or 0
        )
        assert confirmed_cnt == 0

    # Part B: Shift Monitor optional LLM node commits, then checkpointer.put() fails!
    fx_llm = _create_isolated_shift_fixture(
        engine=engine,
        agency_id=agency_a_id,
        code_prefix="M41-CP-LLM",
        offset_days=21,
        with_eligible_replacement=True,
    )
    cancel_llm = client.post(
        f"/api/v1/shifts/{fx_llm['shift_id']}/cancel",
        headers={**coord_headers, "Idempotency-Key": "m41-cp-llm-cancel"},
        json={
            "caregiver_id": str(fx_llm["assigned_cg_id"]),
            "reason": "caregiver_illness",
            "trigger_recovery": False,
        },
    )
    assert cancel_llm.status_code == 200

    real_gw = LLMGateway(settings=settings)
    llm_call_count = 0

    class _CountingLLMGateway:
        def generate(self, req: LLMRequest) -> LLMResponse:
            nonlocal llm_call_count
            llm_call_count += 1
            return real_gw.generate(req)

    with open_postgres_checkpointer(database_url=db_url, setup=True) as real_saver:
        failing_sm_saver = _FailingPutPostgresSaver(real_saver, fail_node="shift_monitor")
        with Session(engine) as session:
            with pytest.raises(RuntimeError, match="Simulated checkpoint failure"):
                WorkflowService(
                    session,
                    settings=settings,
                    llm_gateway=_CountingLLMGateway(),  # type: ignore[arg-type]
                    checkpointer=failing_sm_saver,
                ).start_shift_recovery(
                    agency_id=agency_a_id,
                    shift_id=fx_llm["shift_id"],
                    actor_id="coord:cp-llm",
                    idempotency_key="m41-cp-llm-wf",
                    use_llm_monitor=True,
                )
        assert llm_call_count == 1
        with Session(engine) as s_chk:
            wf_llm_row = s_chk.scalar(
                select(WorkflowRun).where(WorkflowRun.shift_id == fx_llm["shift_id"])
            )
            assert wf_llm_row is not None
            wf_llm_id = wf_llm_row.id

    # Note: because shift_monitor was superstep 1 before its checkpoint was written,
    # resume_from_checkpoint checks cp_meta (which has __start__ input checkpoint count >= 1!)
    # and replays shift_monitor from completed task WITHOUT calling LLMGateway again!
    with Session(engine) as session:
        resumed_llm = WorkflowService(
            session,
            settings=settings,
            llm_gateway=_CountingLLMGateway(),  # type: ignore[arg-type]
        ).resume_workflow(
            agency_id=agency_a_id,
            workflow_id=wf_llm_id,
            actor_id="coord:cp-llm-resume",
        )
        assert resumed_llm.workflow.status == "proposal_ready"
        assert llm_call_count == 1  # Strictly 1 LLM call across crash + resume!
        sm_execs = [e for e in resumed_llm.agent_executions if e.agent_name == "shift_monitor"]
        assert len(sm_execs) == 1
        assert sm_execs[0].model_provider == "fake"
