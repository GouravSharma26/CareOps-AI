"""Agency-scoped append-only shift event persistence repository.

This repository intentionally exposes only append (`record_event`) and read operations.
Mutation (`update`/`delete`) methods are prohibited; PostgreSQL triggers enforce
append-only immutability on `shift_events`.
"""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.shift_event import ShiftEvent
from app.schemas.shift import ShiftEventCreate


class EventRepository:
    """Append-only data access for immutable agency-scoped shift events."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record_event(
        self, payload: ShiftEventCreate, *, entity_id: UUID | None = None
    ) -> ShiftEvent:
        """Append a shift event with idempotency and cancellation constraints enforced by DB."""
        event = ShiftEvent(
            id=entity_id,
            agency_id=payload.agency_id,
            shift_id=payload.shift_id,
            caregiver_id=payload.caregiver_id,
            event_type=payload.event_type,
            source=payload.source,
            idempotency_key=payload.idempotency_key,
            actor_id=payload.actor_id,
            correlation_id=payload.correlation_id,
            event_payload=payload.event_payload,
            occurred_at=payload.occurred_at,
        )
        self._session.add(event)
        self._session.flush()
        return event

    def get_by_id(self, *, agency_id: UUID, event_id: UUID) -> ShiftEvent | None:
        """Fetch an immutable event strictly scoped by `agency_id`."""
        stmt = select(ShiftEvent).where(
            ShiftEvent.id == event_id,
            ShiftEvent.agency_id == agency_id,
        )
        return self._session.scalar(stmt)

    def get_by_idempotency_key(
        self, *, agency_id: UUID, source: str, idempotency_key: str
    ) -> ShiftEvent | None:
        """Look up an existing event by agency, source, and idempotency key."""
        stmt = select(ShiftEvent).where(
            ShiftEvent.agency_id == agency_id,
            ShiftEvent.source == source,
            ShiftEvent.idempotency_key == idempotency_key,
        )
        return self._session.scalar(stmt)

    def list_for_shift(self, *, agency_id: UUID, shift_id: UUID) -> list[ShiftEvent]:
        """List events for an agency-scoped shift ordered chronologically."""
        stmt = (
            select(ShiftEvent)
            .where(ShiftEvent.agency_id == agency_id, ShiftEvent.shift_id == shift_id)
            .order_by(ShiftEvent.occurred_at)
        )
        return list(self._session.scalars(stmt))

    def list_and_count_for_shift(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ShiftEvent], int]:
        """Return paginated chronological events for an agency-scoped shift."""
        filters = [ShiftEvent.agency_id == agency_id, ShiftEvent.shift_id == shift_id]
        total = int(
            self._session.scalar(select(func.count()).select_from(ShiftEvent).where(*filters)) or 0
        )
        stmt = (
            select(ShiftEvent)
            .where(*filters)
            .order_by(ShiftEvent.occurred_at.asc(), ShiftEvent.id.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt)), total

    def count_for_agency(self, agency_id: UUID) -> int:
        """Count immutable shift events recorded for an agency."""
        stmt = select(func.count()).select_from(ShiftEvent).where(ShiftEvent.agency_id == agency_id)
        return int(self._session.scalar(stmt) or 0)
