"""PostgreSQL integration tests for ORM models, constraints, isolation, and Alembic."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.infrastructure.config import get_settings
from app.infrastructure.db import (
    build_engine,
    build_session_factory,
    normalize_psycopg_url,
    requires_ssl,
    session_scope,
)
from app.models.agency import Agency
from app.models.seed_run import SeedRun
from app.models.shift import Shift, ShiftAssignment
from app.models.shift_event import ShiftEvent
from app.repositories.agency_repository import AgencyRepository
from app.repositories.caregiver_repository import CaregiverRepository
from app.repositories.client_repository import ClientRepository
from app.repositories.event_repository import EventRepository
from app.repositories.shift_repository import ShiftRepository
from app.schemas.agency import AgencyCreate
from app.schemas.availability import AvailabilityCreate
from app.schemas.caregiver import CaregiverCreate
from app.schemas.client import ClientCreate
from app.schemas.credential import CredentialCreate, CredentialInvalidate
from app.schemas.shift import (
    ShiftAssignmentCreate,
    ShiftCreate,
    ShiftEventCreate,
    ShiftRequirementCreate,
)
from app.schemas.skill import CaregiverSkillCreate, SkillCreate
from app.services.seed_service import SeedConflictError, SeedService
from app.simulation.generators.synthetic_data import generate_synthetic_dataset

pytestmark = pytest.mark.postgres

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ALEMBIC_INI = _REPO_ROOT / "backend" / "alembic.ini"


def _resolve_test_db_urls() -> tuple[str, str]:
    raw_url = os.getenv("TEST_DATABASE_URL") or get_settings().database_url.get_secret_value()
    normalized = normalize_psycopg_url(raw_url)
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").lower()
    if requires_ssl(normalized) or "neon.tech" in host:
        pytest.skip("Refusing to run destructive test DB recreation against Neon/SSL database")
    if host not in {"localhost", "127.0.0.1", "postgres"}:
        pytest.skip(f"Refusing to run destructive test DB recreation on non-local host '{host}'")

    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_db_url = urlunparse(parsed._replace(path="/careops_ai_test"))
    return admin_url, test_db_url


@pytest.fixture(scope="module")
def pg_engine() -> Iterator[Engine]:
    """Create a fresh empty `careops_ai_test` DB, run Alembic migrations, and yield Engine."""
    admin_url, test_db_url = _resolve_test_db_urls()
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = 'careops_ai_test' AND pid <> pg_backend_pid()"
                )
            )
            conn.execute(text("DROP DATABASE IF EXISTS careops_ai_test"))
            conn.execute(text("CREATE DATABASE careops_ai_test"))
    except Exception as exc:
        admin_engine.dispose()
        pytest.skip(f"Local PostgreSQL unavailable for integration tests: {type(exc).__name__}")

    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", test_db_url)
    command.upgrade(cfg, "0001")
    command.upgrade(cfg, "0002")
    command.upgrade(cfg, "0003")
    command.downgrade(cfg, "0002")
    command.upgrade(cfg, "head")

    engine = build_engine(test_db_url)
    try:
        yield engine
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = 'careops_ai_test' AND pid <> pg_backend_pid()"
                )
            )
            conn.execute(text("DROP DATABASE IF EXISTS careops_ai_test"))
        admin_engine.dispose()


@pytest.fixture
def db_session(pg_engine: Engine) -> Iterator[Session]:
    """Provide an isolated database session that rolls back after each test."""
    connection = pg_engine.connect()
    outer_tx = connection.begin()
    factory: sessionmaker[Session] = build_session_factory(pg_engine)
    session = factory(bind=connection)
    try:
        yield session
    finally:
        session.close()
        outer_tx.rollback()
        connection.close()


def _seed_two_agencies(session: Session) -> dict[str, Any]:
    agencies = AgencyRepository(session)
    clients = ClientRepository(session)
    caregivers = CaregiverRepository(session)
    shifts = ShiftRepository(session)

    now = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
    a1 = agencies.create(AgencyCreate(slug=f"ag1-{uuid4().hex[:6]}", name="Agency One"))
    a2 = agencies.create(AgencyCreate(slug=f"ag2-{uuid4().hex[:6]}", name="Agency Two"))

    c1 = clients.create(
        ClientCreate(
            agency_id=a1.id,
            synthetic_code="CL-1",
            display_name="Client One",
            service_region="North",
            service_address_synthetic="10 Test Rd",
        )
    )
    c2 = clients.create(
        ClientCreate(
            agency_id=a2.id,
            synthetic_code="CL-2",
            display_name="Client Two",
            service_region="South",
            service_address_synthetic="20 Test Rd",
        )
    )
    cg1 = caregivers.create(
        CaregiverCreate(
            agency_id=a1.id,
            synthetic_code="CG-1",
            display_name="Caregiver One",
            synthetic_phone="+1-555-010-0001",
            home_region="North",
        )
    )
    cg2 = caregivers.create(
        CaregiverCreate(
            agency_id=a1.id,
            synthetic_code="CG-2",
            display_name="Caregiver Two",
            synthetic_phone="+1-555-010-0002",
            home_region="North",
        )
    )
    cg_other = caregivers.create(
        CaregiverCreate(
            agency_id=a2.id,
            synthetic_code="CG-OTHER",
            display_name="Caregiver Other",
            synthetic_phone="+1-555-010-0003",
            home_region="South",
        )
    )
    sk1 = caregivers.create_skill(SkillCreate(agency_id=a1.id, code="ADL", name="ADL Support"))
    sk_other = caregivers.create_skill(SkillCreate(agency_id=a2.id, code="ADL", name="ADL Support"))
    sh1 = shifts.create(
        ShiftCreate(
            agency_id=a1.id,
            client_id=c1.id,
            external_ref="SH-1",
            start_at=now,
            end_at=now + timedelta(hours=4),
            service_region="North",
            required_staff_count=2,
        )
    )
    sh2 = shifts.create(
        ShiftCreate(
            agency_id=a1.id,
            client_id=c1.id,
            external_ref="SH-2",
            start_at=now + timedelta(hours=2),
            end_at=now + timedelta(hours=6),
            service_region="North",
        )
    )
    return {
        "now": now,
        "a1": a1,
        "a2": a2,
        "c1": c1,
        "c2": c2,
        "cg1": cg1,
        "cg2": cg2,
        "cg_other": cg_other,
        "sk1": sk1,
        "sk_other": sk_other,
        "sh1": sh1,
        "sh2": sh2,
    }


def test_18_migration_created_all_core_tables_and_extension(pg_engine: Engine) -> None:
    inspector = inspect(pg_engine)
    tables = set(inspector.get_table_names())
    expected = {
        "agencies",
        "clients",
        "caregivers",
        "skills",
        "caregiver_skills",
        "credentials",
        "caregiver_availability",
        "shifts",
        "shift_requirements",
        "shift_assignments",
        "shift_events",
        "seed_runs",
        "alembic_version",
    }
    assert expected.issubset(tables)
    with pg_engine.connect() as conn:
        has_gist = conn.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'btree_gist'")
        ).scalar_one()
        assert has_gist == 1


def test_1_to_5_agency_client_caregiver_and_duplicate_skill_rejection(db_session: Session) -> None:
    fx = _seed_two_agencies(db_session)
    caregivers = CaregiverRepository(db_session)

    link = caregivers.add_caregiver_skill(
        CaregiverSkillCreate(
            agency_id=fx["a1"].id,
            caregiver_id=fx["cg1"].id,
            skill_id=fx["sk1"].id,
            proficiency=4,
        )
    )
    assert link.proficiency == 4

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            caregivers.add_caregiver_skill(
                CaregiverSkillCreate(
                    agency_id=fx["a1"].id,
                    caregiver_id=fx["cg1"].id,
                    skill_id=fx["sk1"].id,
                    proficiency=5,
                )
            )


def test_6_and_7_credential_expiry_invalidation_and_missing_credentials(
    db_session: Session,
) -> None:
    fx = _seed_two_agencies(db_session)
    caregivers = CaregiverRepository(db_session)
    now = fx["now"]

    # cg2 has zero credentials -> missing credentials
    assert (
        caregivers.list_valid_credentials(
            agency_id=fx["a1"].id, caregiver_id=fx["cg2"].id, as_of=now
        )
        == []
    )

    # Expired credential is excluded
    caregivers.create_credential(
        CredentialCreate(
            agency_id=fx["a1"].id,
            caregiver_id=fx["cg1"].id,
            credential_type="CPR",
            credential_number_synthetic="CPR-EXP",
            status="valid",
            issued_at=now - timedelta(days=365),
            expires_at=now - timedelta(days=1),
        )
    )
    assert (
        caregivers.list_valid_credentials(
            agency_id=fx["a1"].id, caregiver_id=fx["cg1"].id, as_of=now
        )
        == []
    )

    # Valid credential becomes excluded after invalidation
    valid_cred = caregivers.create_credential(
        CredentialCreate(
            agency_id=fx["a1"].id,
            caregiver_id=fx["cg1"].id,
            credential_type="BG_CHECK",
            credential_number_synthetic="BG-OK",
            status="valid",
            issued_at=now - timedelta(days=10),
            expires_at=now + timedelta(days=180),
        )
    )
    assert (
        len(
            caregivers.list_valid_credentials(
                agency_id=fx["a1"].id, caregiver_id=fx["cg1"].id, as_of=now
            )
        )
        == 1
    )

    caregivers.invalidate_credential(
        agency_id=fx["a1"].id,
        credential_id=valid_cred.id,
        payload=CredentialInvalidate(
            status="revoked",
            invalidation_reason="Audit review test",
            invalidated_at=now,
        ),
    )
    assert (
        caregivers.list_valid_credentials(
            agency_id=fx["a1"].id, caregiver_id=fx["cg1"].id, as_of=now
        )
        == []
    )


def test_8_and_9_availability_and_shift_interval_check_constraints(db_session: Session) -> None:
    fx = _seed_two_agencies(db_session)
    now = fx["now"]
    caregivers = CaregiverRepository(db_session)

    win = caregivers.add_availability(
        AvailabilityCreate(
            agency_id=fx["a1"].id,
            caregiver_id=fx["cg1"].id,
            start_at=now,
            end_at=now + timedelta(hours=8),
        )
    )
    assert win.end_at > win.start_at

    # Direct SQL insert bypassing Pydantic verifies PostgreSQL check constraint
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO caregiver_availability "
                    "(id, agency_id, caregiver_id, start_at, end_at) "
                    "VALUES (:id, :ag, :cg, :st, :en)"
                ),
                {
                    "id": str(uuid4()),
                    "ag": str(fx["a1"].id),
                    "cg": str(fx["cg1"].id),
                    "st": now,
                    "en": now - timedelta(hours=1),
                },
            )

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            bad_shift = Shift(
                agency_id=fx["a1"].id,
                client_id=fx["c1"].id,
                external_ref="SH-INVALID-INTERVAL",
                start_at=now,
                end_at=now,
                service_region="North",
            )
            db_session.add(bad_shift)
            db_session.flush()


def test_10_and_11_shift_requirements_and_multiple_caregivers_per_shift(
    db_session: Session,
) -> None:
    fx = _seed_two_agencies(db_session)
    shifts = ShiftRepository(db_session)
    now = fx["now"]

    req = shifts.add_requirement(
        ShiftRequirementCreate(
            agency_id=fx["a1"].id,
            shift_id=fx["sh1"].id,
            skill_id=fx["sk1"].id,
            minimum_proficiency=3,
            is_mandatory=True,
        )
    )
    assert req.shift_id == fx["sh1"].id
    assert len(shifts.list_requirements(agency_id=fx["a1"].id, shift_id=fx["sh1"].id)) == 1

    # Multiple distinct caregivers confirmed on the same shift (required_staff_count=2)
    shifts.create_assignment(
        ShiftAssignmentCreate(
            agency_id=fx["a1"].id,
            shift_id=fx["sh1"].id,
            caregiver_id=fx["cg1"].id,
            status="confirmed",
            assignment_start_at=now,
            assignment_end_at=now + timedelta(hours=4),
        )
    )
    shifts.create_assignment(
        ShiftAssignmentCreate(
            agency_id=fx["a1"].id,
            shift_id=fx["sh1"].id,
            caregiver_id=fx["cg2"].id,
            status="confirmed",
            assignment_start_at=now,
            assignment_end_at=now + timedelta(hours=4),
        )
    )
    assigned = shifts.list_assignments_for_shift(agency_id=fx["a1"].id, shift_id=fx["sh1"].id)
    assert len(assigned) == 2


def test_12_assignment_overlap_exclusion_covers_confirmed_and_completed(
    db_session: Session,
) -> None:
    fx = _seed_two_agencies(db_session)
    shifts = ShiftRepository(db_session)
    now = fx["now"]

    # Confirmed vs confirmed overlap rejected
    first_asg = shifts.create_assignment(
        ShiftAssignmentCreate(
            agency_id=fx["a1"].id,
            shift_id=fx["sh1"].id,
            caregiver_id=fx["cg1"].id,
            status="confirmed",
            assignment_start_at=now,
            assignment_end_at=now + timedelta(hours=4),
        )
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            shifts.create_assignment(
                ShiftAssignmentCreate(
                    agency_id=fx["a1"].id,
                    shift_id=fx["sh2"].id,
                    caregiver_id=fx["cg1"].id,
                    status="confirmed",
                    assignment_start_at=now + timedelta(hours=2),
                    assignment_end_at=now + timedelta(hours=6),
                )
            )

    # Transition first assignment to completed -> completed vs confirmed overlap still rejected
    first_asg.status = "completed"
    db_session.flush()
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            shifts.create_assignment(
                ShiftAssignmentCreate(
                    agency_id=fx["a1"].id,
                    shift_id=fx["sh2"].id,
                    caregiver_id=fx["cg1"].id,
                    status="confirmed",
                    assignment_start_at=now + timedelta(hours=1),
                    assignment_end_at=now + timedelta(hours=3),
                )
            )

    # Confirmed vs completed overlap (inserting completed over existing confirmed) rejected
    cg2_confirmed = shifts.create_assignment(
        ShiftAssignmentCreate(
            agency_id=fx["a1"].id,
            shift_id=fx["sh1"].id,
            caregiver_id=fx["cg2"].id,
            status="confirmed",
            assignment_start_at=now,
            assignment_end_at=now + timedelta(hours=4),
        )
    )
    assert cg2_confirmed.status == "confirmed"
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            shifts.create_assignment(
                ShiftAssignmentCreate(
                    agency_id=fx["a1"].id,
                    shift_id=fx["sh2"].id,
                    caregiver_id=fx["cg2"].id,
                    status="completed",
                    assignment_start_at=now + timedelta(hours=2),
                    assignment_end_at=now + timedelta(hours=5),
                )
            )

    # Cancelled and superseded assignments do NOT block new confirmed scheduling
    sh3 = shifts.create(
        ShiftCreate(
            agency_id=fx["a1"].id,
            client_id=fx["c1"].id,
            external_ref="SH-3",
            start_at=now + timedelta(hours=10),
            end_at=now + timedelta(hours=14),
            service_region="North",
        )
    )
    shifts.create_assignment(
        ShiftAssignmentCreate(
            agency_id=fx["a1"].id,
            shift_id=sh3.id,
            caregiver_id=fx["cg1"].id,
            status="cancelled",
            assignment_start_at=now + timedelta(hours=10),
            assignment_end_at=now + timedelta(hours=14),
        )
    )
    shifts.create_assignment(
        ShiftAssignmentCreate(
            agency_id=fx["a1"].id,
            shift_id=sh3.id,
            caregiver_id=fx["cg2"].id,
            status="superseded",
            assignment_start_at=now + timedelta(hours=10),
            assignment_end_at=now + timedelta(hours=14),
        )
    )
    # Re-assign cg1 to [now+10h, now+14h) confirmed + cg2 to adjacent [now+4h, now+10h) confirmed
    reassigned = shifts.create_assignment(
        ShiftAssignmentCreate(
            agency_id=fx["a1"].id,
            shift_id=sh3.id,
            caregiver_id=fx["cg1"].id,
            status="confirmed",
            assignment_start_at=now + timedelta(hours=10),
            assignment_end_at=now + timedelta(hours=14),
        )
    )
    adjacent = shifts.create_assignment(
        ShiftAssignmentCreate(
            agency_id=fx["a1"].id,
            shift_id=sh3.id,
            caregiver_id=fx["cg2"].id,
            status="confirmed",
            assignment_start_at=now + timedelta(hours=4),
            assignment_end_at=now + timedelta(hours=10),
        )
    )
    assert isinstance(reassigned, ShiftAssignment)
    assert adjacent.assignment_start_at == now + timedelta(hours=4)


def test_12b_shiftevent_history_prevents_hard_delete_and_allows_soft_status(
    db_session: Session,
) -> None:
    fx = _seed_two_agencies(db_session)
    events = EventRepository(db_session)
    now = fx["now"]

    events.record_event(
        ShiftEventCreate(
            agency_id=fx["a1"].id,
            shift_id=fx["sh1"].id,
            caregiver_id=fx["cg1"].id,
            event_type="caregiver_cancellation",
            source="coordinator_ui",
            idempotency_key="immutable-event-1",
            occurred_at=now,
        )
    )

    # Hard deletion of referenced caregiver blocked (ORM and SQL)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.delete(fx["cg1"])
            db_session.flush()

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("DELETE FROM caregivers WHERE id = :id"),
                {"id": str(fx["cg1"].id)},
            )

    # Hard deletion of shift with historical events blocked (no ORM cascade, DB RESTRICT)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.delete(fx["sh1"])
            db_session.flush()

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("DELETE FROM shifts WHERE id = :id"),
                {"id": str(fx["sh1"].id)},
            )

    # Soft inactivation and shift archival/cancellation succeed and preserve events
    fx["cg1"].status = "inactive"
    fx["sh1"].status = "archived"
    db_session.flush()
    remaining_events = db_session.scalars(
        select(ShiftEvent).where(ShiftEvent.shift_id == fx["sh1"].id)
    ).all()
    assert len(remaining_events) == 1
    assert remaining_events[0].caregiver_id == fx["cg1"].id


def test_12c_shiftevent_append_only_triggers_block_update_and_delete(
    db_session: Session,
) -> None:
    fx = _seed_two_agencies(db_session)
    events = EventRepository(db_session)
    now = fx["now"]

    # Repository must not expose mutation methods
    for forbidden_method in ("update", "update_event", "delete", "delete_event"):
        assert not hasattr(EventRepository, forbidden_method)

    # Normal INSERT succeeds
    event = events.record_event(
        ShiftEventCreate(
            agency_id=fx["a1"].id,
            shift_id=fx["sh1"].id,
            caregiver_id=fx["cg1"].id,
            event_type="caregiver_cancellation",
            source="coordinator_ui",
            idempotency_key="append-only-test-1",
            event_payload={"reason": "synthetic_illness"},
            occurred_at=now,
        )
    )

    # Direct SQL UPDATE fails at database trigger level
    with pytest.raises(DBAPIError, match="shift_events is append-only"):
        with db_session.begin_nested():
            db_session.execute(
                text("UPDATE shift_events SET event_payload = '{}' WHERE id = :id"),
                {"id": str(event.id)},
            )

    # Direct SQL DELETE fails at database trigger level
    with pytest.raises(DBAPIError, match="shift_events is append-only"):
        with db_session.begin_nested():
            db_session.execute(
                text("DELETE FROM shift_events WHERE id = :id"),
                {"id": str(event.id)},
            )

    # ORM UPDATE fails at database trigger level
    with pytest.raises(DBAPIError, match="shift_events is append-only"):
        with db_session.begin_nested():
            event.event_payload = {"tampered": True}
            db_session.flush()
    db_session.expire(event)

    # ORM DELETE fails at database trigger level
    with pytest.raises(DBAPIError, match="shift_events is append-only"):
        with db_session.begin_nested():
            db_session.delete(event)
            db_session.flush()
    db_session.expire(event)

    # Caregiver and shift archival continue to work and event history remains intact
    fx["cg1"].status = "inactive"
    fx["sh1"].status = "archived"
    db_session.flush()

    fetched = events.get_by_id(agency_id=fx["a1"].id, event_id=event.id)
    assert fetched is not None
    assert fetched.event_payload == {"reason": "synthetic_illness"}
    assert len(events.list_for_shift(agency_id=fx["a1"].id, shift_id=fx["sh1"].id)) == 1


def test_13_duplicate_cancellation_event_rejected(db_session: Session) -> None:
    fx = _seed_two_agencies(db_session)
    events = EventRepository(db_session)
    now = fx["now"]

    events.record_event(
        ShiftEventCreate(
            agency_id=fx["a1"].id,
            shift_id=fx["sh1"].id,
            caregiver_id=fx["cg1"].id,
            event_type="caregiver_cancellation",
            source="coordinator_ui",
            idempotency_key="cancel-key-1",
            occurred_at=now,
        )
    )

    # Duplicate idempotency key rejected
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            events.record_event(
                ShiftEventCreate(
                    agency_id=fx["a1"].id,
                    shift_id=fx["sh1"].id,
                    caregiver_id=fx["cg1"].id,
                    event_type="caregiver_cancellation",
                    source="coordinator_ui",
                    idempotency_key="cancel-key-1",
                    occurred_at=now,
                )
            )

    # Duplicate caregiver cancellation on same shift even with new idempotency key rejected
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            events.record_event(
                ShiftEventCreate(
                    agency_id=fx["a1"].id,
                    shift_id=fx["sh1"].id,
                    caregiver_id=fx["cg1"].id,
                    event_type="caregiver_cancellation",
                    source="webhook_retry",
                    idempotency_key="cancel-key-2",
                    occurred_at=now,
                )
            )


def test_14_and_15_cross_agency_isolation_and_foreign_key_violations(db_session: Session) -> None:
    fx = _seed_two_agencies(db_session)
    caregivers = CaregiverRepository(db_session)
    shifts = ShiftRepository(db_session)
    now = fx["now"]

    # Agency 2 repository reads cannot see Agency 1 records
    assert caregivers.get_by_id(agency_id=fx["a2"].id, caregiver_id=fx["cg1"].id) is None
    assert shifts.get_by_id(agency_id=fx["a2"].id, shift_id=fx["sh1"].id) is None

    # Cross-agency assignment rejected by composite FK (caregiver from a2 on shift in a1)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            shifts.create_assignment(
                ShiftAssignmentCreate(
                    agency_id=fx["a1"].id,
                    shift_id=fx["sh1"].id,
                    caregiver_id=fx["cg_other"].id,
                    status="proposed",
                    assignment_start_at=now,
                    assignment_end_at=now + timedelta(hours=4),
                )
            )

    # Non-existent client FK rejected
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            shifts.create(
                ShiftCreate(
                    agency_id=fx["a1"].id,
                    client_id=uuid4(),
                    external_ref="SH-BAD-FK",
                    start_at=now,
                    end_at=now + timedelta(hours=2),
                    service_region="North",
                )
            )


def test_16_transaction_rollback_leaves_database_unchanged(pg_engine: Engine) -> None:
    factory = build_session_factory(pg_engine)
    slug = f"rollback-{uuid4().hex[:8]}"

    with pytest.raises(RuntimeError, match="force_rollback"):
        session = factory()
        try:
            AgencyRepository(session).create(AgencyCreate(slug=slug, name="Rollback Agency"))
            raise RuntimeError("force_rollback")
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    verify_session = factory()
    try:
        assert AgencyRepository(verify_session).get_by_slug(slug) is None
    finally:
        verify_session.close()


def test_17_repeatable_idempotent_seed_provenance_and_conflict_detection(
    db_session: Session,
) -> None:
    dataset = generate_synthetic_dataset(profile_name="small", seed=42)
    service = SeedService(db_session)

    first = service.seed_dataset(dataset)
    assert first.idempotent_replay is False
    assert first.seed_run_id is not None
    assert first.status == "completed"
    assert first.inserted_counts == dataset.counts()

    stored_run = db_session.get(SeedRun, first.seed_run_id)
    assert stored_run is not None
    assert stored_run.dataset_checksum == dataset.checksum
    assert stored_run.generator_version == dataset.generator_version
    assert stored_run.completed_at is not None

    # Identical replay returns idempotent_replay=True with zero inserts
    second = service.seed_dataset(dataset)
    assert second.idempotent_replay is True
    assert second.seed_run_id == first.seed_run_id
    assert all(count == 0 for count in second.inserted_counts.values())

    # Conflicting checksum / generator_version for same (dataset_version, profile, seed) rejected
    conflicting = replace(dataset, checksum="0" * 64)
    with pytest.raises(SeedConflictError, match="Conflicting dataset configuration"):
        service.seed_dataset(conflicting)


def test_17b_failed_seed_and_concurrent_seed_executions(pg_engine: Engine) -> None:
    factory = build_session_factory(pg_engine)
    dataset = generate_synthetic_dataset(profile_name="small", seed=77)

    # Ensure clean slate for seed=77 / SeedRun tests
    with session_scope(factory) as s:
        s.execute(text("DELETE FROM shift_events"))
        s.execute(text("DELETE FROM shift_assignments"))
        s.execute(text("DELETE FROM shift_requirements"))
        s.execute(text("DELETE FROM shifts"))
        s.execute(text("DELETE FROM caregiver_availability"))
        s.execute(text("DELETE FROM credentials"))
        s.execute(text("DELETE FROM caregiver_skills"))
        s.execute(text("DELETE FROM caregivers"))
        s.execute(text("DELETE FROM clients"))
        s.execute(text("DELETE FROM skills"))
        s.execute(text("DELETE FROM agencies"))
        s.execute(text("DELETE FROM seed_runs"))

    # Failed seed transaction must NOT persist a completed SeedRun record
    bad_dataset = replace(dataset, checksum="bad")
    with pytest.raises(RuntimeError, match="simulated_failure"):
        with session_scope(factory) as s:
            SeedService(s).seed_dataset(bad_dataset)
            raise RuntimeError("simulated_failure")

    with session_scope(factory) as s:
        assert s.scalars(select(SeedRun)).all() == []

    # Concurrent seed runs with 4 threads must all succeed without duplicates or failures
    def _worker() -> tuple[bool, int]:
        with session_scope(factory) as s:
            report = SeedService(s).seed_dataset(dataset)
            return report.idempotent_replay, sum(report.inserted_counts.values())

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: _worker(), range(4)))

    non_replays = [r for r in results if not r[0]]
    replays = [r for r in results if r[0]]
    assert len(non_replays) == 1
    assert len(replays) == 3
    assert non_replays[0][1] == sum(dataset.counts().values())
    assert all(r[1] == 0 for r in replays)

    with session_scope(factory) as s:
        runs = s.scalars(select(SeedRun)).all()
        agencies = s.scalars(select(Agency)).all()
        assert len(runs) == 1
        assert runs[0].status == "completed"
        assert len(agencies) == dataset.counts()["agencies"]
