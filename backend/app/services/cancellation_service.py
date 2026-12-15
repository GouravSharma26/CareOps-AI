"""Transactional shift cancellation service with Idempotency-Key enforcement."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.shift_monitor import categorize_cancellation_reason
from app.models.base import utc_now
from app.models.shift import Shift, ShiftAssignment
from app.models.shift_event import ShiftEvent
from app.models.workflow import WorkflowOutbox
from app.repositories.caregiver_repository import CaregiverRepository
from app.repositories.event_repository import EventRepository
from app.repositories.idempotency_repository import IdempotencyRepository
from app.repositories.shift_repository import ShiftRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.shift import ShiftEventCreate, ShiftEventRead
from app.services.errors import (
    BadRequestError,
    ConflictError,
    IdempotencyConflictError,
    NotFoundError,
)


@dataclass(frozen=True)
class CancellationOutcome:
    """Result returned by `CancellationService.cancel_shift`."""

    event: dict[str, Any]
    shift_id: UUID
    shift_status: str
    shift_version: int
    cancelled_assignment_ids: list[UUID]
    idempotent_replay: bool


class CancellationService:
    """Handles idempotent, agency-scoped shift and caregiver cancellations."""

    OPERATION_NAME = "shift_cancel"

    def __init__(self, session: Session) -> None:
        self._session = session
        self._caregivers = CaregiverRepository(session)
        self._shifts = ShiftRepository(session)
        self._events = EventRepository(session)
        self._idempotency = IdempotencyRepository(session)
        self._workflows = WorkflowRepository(session)

    def cancel_shift(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        actor_id: str,
        idempotency_key: str,
        caregiver_id: UUID | None = None,
        reason: str = "caregiver_unavailable",
        source: str = "coordinator_api",
        cancel_entire_shift: bool = False,
        expected_version: int | None = None,
        occurred_at: datetime | None = None,
        correlation_id: str | None = None,
        trigger_recovery: bool = True,
    ) -> CancellationOutcome:
        """Record an idempotent cancellation event and update shift/assignment state."""
        normalized_key = idempotency_key.strip()
        if len(normalized_key) < 2 or len(normalized_key) > 160:
            raise BadRequestError("Idempotency-Key header must be between 2 and 160 characters")

        request_hash = _compute_request_hash(
            shift_id=shift_id,
            caregiver_id=caregiver_id,
            reason=reason,
            source=source,
            cancel_entire_shift=cancel_entire_shift,
            expected_version=expected_version,
            occurred_at=occurred_at,
            trigger_recovery=trigger_recovery,
        )

        # Serialize concurrent attempts sharing the same `(agency_id, operation, key)`
        # so replays see the committed response cleanly instead of colliding on INSERT.
        self._idempotency.acquire_lock(
            agency_id=agency_id,
            operation=self.OPERATION_NAME,
            idempotency_key=normalized_key,
        )
        existing_record = self._idempotency.get_record(
            agency_id=agency_id,
            operation=self.OPERATION_NAME,
            idempotency_key=normalized_key,
        )
        if existing_record is not None:
            if existing_record.request_hash != request_hash:
                raise IdempotencyConflictError(
                    "Idempotency-Key was already used with a different cancellation payload"
                )
            body = existing_record.response_json
            return CancellationOutcome(
                event=dict(body["event"]),
                shift_id=UUID(body["shift_id"]),
                shift_status=str(body["shift_status"]),
                shift_version=int(body["shift_version"]),
                cancelled_assignment_ids=[UUID(item) for item in body["cancelled_assignment_ids"]],
                idempotent_replay=True,
            )

        shift = self._shifts.get_by_id_for_update(agency_id=agency_id, shift_id=shift_id)
        if shift is None:
            raise NotFoundError("Shift not found")

        if expected_version is not None and shift.version != expected_version:
            raise ConflictError(
                f"Shift version conflict: expected {expected_version}, found {shift.version}"
            )
        if shift.status in ("cancelled", "completed", "archived"):
            raise ConflictError(f"Shift cannot be cancelled from status '{shift.status}'")

        assignments = self._shifts.list_assignments_for_shift(
            agency_id=agency_id, shift_id=shift_id
        )
        active_assignments = [a for a in assignments if a.status in ("proposed", "confirmed")]
        cancelled_assignment_ids: list[UUID] = []

        if caregiver_id is not None:
            caregiver = self._caregivers.get_by_id(agency_id=agency_id, caregiver_id=caregiver_id)
            if caregiver is None:
                raise NotFoundError("Caregiver not found")
            matching = [a for a in active_assignments if a.caregiver_id == caregiver_id]
            if not matching:
                raise ConflictError("Caregiver does not have an active assignment on this shift")
            for assignment in matching:
                updated_assignment = self._session.scalar(
                    update(ShiftAssignment)
                    .where(
                        ShiftAssignment.id == assignment.id,
                        ShiftAssignment.agency_id == agency_id,
                        ShiftAssignment.version == assignment.version,
                    )
                    .values(
                        status="cancelled",
                        version=ShiftAssignment.version + 1,
                        updated_at=utc_now(),
                    )
                    .returning(ShiftAssignment),
                    execution_options={"populate_existing": True},
                )
                if updated_assignment is None:
                    raise ConflictError("Concurrent assignment modification detected")
                cancelled_assignment_ids.append(assignment.id)

            remaining_confirmed = [
                a
                for a in active_assignments
                if a.id not in cancelled_assignment_ids and a.status == "confirmed"
            ]
            event_type = "caregiver_cancellation"
            if cancel_entire_shift:
                new_shift_status = "cancelled"
            elif len(remaining_confirmed) < shift.required_staff_count:
                new_shift_status = "uncovered"
            else:
                new_shift_status = shift.status
        else:
            if not cancel_entire_shift and active_assignments:
                raise BadRequestError("caregiver_id is required unless cancelling the entire shift")
            for assignment in active_assignments:
                updated_assignment = self._session.scalar(
                    update(ShiftAssignment)
                    .where(
                        ShiftAssignment.id == assignment.id,
                        ShiftAssignment.agency_id == agency_id,
                        ShiftAssignment.version == assignment.version,
                    )
                    .values(
                        status="cancelled",
                        version=ShiftAssignment.version + 1,
                        updated_at=utc_now(),
                    )
                    .returning(ShiftAssignment),
                    execution_options={"populate_existing": True},
                )
                if updated_assignment is None:
                    raise ConflictError("Concurrent assignment modification detected")
                cancelled_assignment_ids.append(assignment.id)
            event_type = "shift_cancelled" if cancel_entire_shift else "caregiver_cancellation"
            new_shift_status = "cancelled" if cancel_entire_shift else "uncovered"

        event_occurred_at = occurred_at or datetime.now(UTC)
        event_idempotency_key = f"api:{normalized_key}"
        previous_shift_status = shift.status
        current_shift_version = expected_version if expected_version is not None else shift.version
        event_payload = ShiftEventCreate(
            agency_id=agency_id,
            shift_id=shift_id,
            caregiver_id=caregiver_id,
            event_type=event_type,
            source=source,
            idempotency_key=event_idempotency_key,
            actor_id=actor_id,
            correlation_id=correlation_id,
            event_payload={
                "reason": reason,
                "cancel_entire_shift": cancel_entire_shift,
                "cancelled_assignment_ids": [str(item) for item in cancelled_assignment_ids],
                "previous_shift_status": previous_shift_status,
                "new_shift_status": new_shift_status,
            },
            occurred_at=event_occurred_at,
        )

        updated_shift = self._session.scalar(
            update(Shift)
            .where(
                Shift.id == shift_id,
                Shift.agency_id == agency_id,
                Shift.version == current_shift_version,
            )
            .values(
                status=new_shift_status,
                version=Shift.version + 1,
                updated_at=utc_now(),
            )
            .returning(Shift),
            execution_options={"populate_existing": True},
        )
        if updated_shift is None:
            raise ConflictError("Shift was concurrently modified before cancellation completed")
        shift = updated_shift

        try:
            event: ShiftEvent = self._events.record_event(event_payload)
            if trigger_recovery:
                self._workflows.add_outbox(
                    WorkflowOutbox(
                        agency_id=agency_id,
                        shift_id=shift_id,
                        trigger_event_id=event.id,
                        workflow_type="shift_recovery",
                        idempotency_key=f"shift-cancel:{event.id}",
                        status="pending",
                        attempt_count=0,
                        payload_json={
                            "reason_category": categorize_cancellation_reason(reason),
                            "initiated_by": actor_id,
                            "correlation_id": correlation_id,
                            "cancel_entire_shift": cancel_entire_shift,
                        },
                    )
                )
            serialized_event = ShiftEventRead.model_validate(event).model_dump(mode="json")
            response_json: dict[str, Any] = {
                "event": serialized_event,
                "shift_id": str(shift.id),
                "shift_status": shift.status,
                "shift_version": shift.version,
                "cancelled_assignment_ids": [str(item) for item in cancelled_assignment_ids],
                "idempotent_replay": False,
            }
            self._idempotency.save_record(
                agency_id=agency_id,
                operation=self.OPERATION_NAME,
                idempotency_key=normalized_key,
                request_hash=request_hash,
                status_code=200,
                response_json=response_json,
            )
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "Cancellation conflicts with an existing cancellation event or idempotency record"
            ) from exc

        return CancellationOutcome(
            event=serialized_event,
            shift_id=shift.id,
            shift_status=shift.status,
            shift_version=shift.version,
            cancelled_assignment_ids=cancelled_assignment_ids,
            idempotent_replay=False,
        )


def _compute_request_hash(
    *,
    shift_id: UUID,
    caregiver_id: UUID | None,
    reason: str,
    source: str,
    cancel_entire_shift: bool,
    expected_version: int | None,
    occurred_at: datetime | None,
    trigger_recovery: bool,
) -> str:
    canonical = json.dumps(
        {
            "shift_id": str(shift_id),
            "caregiver_id": str(caregiver_id) if caregiver_id is not None else None,
            "reason": reason,
            "source": source,
            "cancel_entire_shift": cancel_entire_shift,
            "expected_version": expected_version,
            "occurred_at": occurred_at.isoformat() if occurred_at is not None else None,
            "trigger_recovery": trigger_recovery,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
