"""Unit tests for Milestone 1 Pydantic schemas, synthetic generator, and session helpers."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.infrastructure.db import session_scope
from app.schemas.availability import AvailabilityCreate
from app.schemas.credential import CredentialCreate
from app.schemas.shift import ShiftAssignmentCreate, ShiftCreate
from app.services.data_validation import validate_synthetic_dataset
from app.simulation.generators.synthetic_data import generate_synthetic_dataset


def test_schemas_reject_invalid_intervals_and_naive_datetimes() -> None:
    now = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)
    naive = datetime(2026, 12, 15, 8, 0)  # noqa: DTZ001 - intentional naive test input

    with pytest.raises(ValidationError, match="end_at"):
        ShiftCreate(
            agency_id=uuid4(),
            client_id=uuid4(),
            external_ref="SH-BAD-1",
            start_at=now,
            end_at=now,
            service_region="Northside",
        )

    with pytest.raises(ValidationError, match="timezone"):
        ShiftCreate(
            agency_id=uuid4(),
            client_id=uuid4(),
            external_ref="SH-BAD-2",
            start_at=naive,
            end_at=now + timedelta(hours=2),
            service_region="Northside",
        )

    with pytest.raises(ValidationError, match="end_at"):
        AvailabilityCreate(
            agency_id=uuid4(),
            caregiver_id=uuid4(),
            start_at=now,
            end_at=now - timedelta(minutes=10),
        )

    with pytest.raises(ValidationError, match="expires_at"):
        CredentialCreate(
            agency_id=uuid4(),
            caregiver_id=uuid4(),
            credential_type="CPR_FIRST_AID",
            credential_number_synthetic="SYN-1",
            issued_at=now,
            expires_at=now - timedelta(days=1),
        )

    with pytest.raises(ValidationError, match="assignment_end_at"):
        ShiftAssignmentCreate(
            agency_id=uuid4(),
            shift_id=uuid4(),
            caregiver_id=uuid4(),
            assignment_start_at=now,
            assignment_end_at=now,
        )


def test_synthetic_generator_reproducibility_and_validation() -> None:
    ds_a = generate_synthetic_dataset(profile_name="small", seed=42)
    ds_b = generate_synthetic_dataset(profile_name="small", seed=42)
    ds_other = generate_synthetic_dataset(profile_name="small", seed=99)

    assert ds_a.checksum == ds_b.checksum
    assert ds_a.checksum != ds_other.checksum
    assert ds_a.agencies[0].entity_id == ds_b.agencies[0].entity_id

    report_small = validate_synthetic_dataset(ds_a)
    assert report_small.valid is True
    assert report_small.issues == []

    # Verify dataset includes expired, revoked, missing credentials, multi-staff, and cancellations
    statuses = {c.payload.status for c in ds_a.credentials}
    assert {"valid", "expired", "revoked"}.issubset(statuses)
    assert any(sh.payload.required_staff_count >= 2 for sh in ds_a.shifts)
    assert any(ev.payload.event_type == "caregiver_cancellation" for ev in ds_a.shift_events)

    ds_eval = generate_synthetic_dataset(profile_name="eval", seed=42)
    report_eval = validate_synthetic_dataset(ds_eval)
    assert report_eval.valid is True
    assert ds_eval.counts()["shifts"] > ds_a.counts()["shifts"]


def test_session_scope_commits_and_rolls_back_on_error() -> None:
    mock_session = MagicMock()
    factory = MagicMock(return_value=mock_session)

    with session_scope(factory) as s:
        assert s is mock_session
    mock_session.commit.assert_called_once()
    mock_session.rollback.assert_not_called()
    mock_session.close.assert_called_once()

    mock_session.reset_mock()
    with pytest.raises(RuntimeError, match="boom"):
        with session_scope(factory):
            raise RuntimeError("boom")
    mock_session.commit.assert_not_called()
    mock_session.rollback.assert_called_once()
    mock_session.close.assert_called_once()
