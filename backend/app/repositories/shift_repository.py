"""Agency-scoped shift, requirement, and assignment persistence repository."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from app.models.shift import Shift, ShiftAssignment, ShiftRequirement
from app.schemas.shift import ShiftAssignmentCreate, ShiftCreate, ShiftRequirementCreate


class ShiftRepository:
    """Data access for agency-scoped shifts, requirements, and assignments."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, payload: ShiftCreate, *, entity_id: UUID | None = None) -> Shift:
        """Create an agency-scoped shift."""
        shift = Shift(
            id=entity_id,
            agency_id=payload.agency_id,
            client_id=payload.client_id,
            external_ref=payload.external_ref,
            start_at=payload.start_at,
            end_at=payload.end_at,
            timezone=payload.timezone,
            service_region=payload.service_region,
            status=payload.status,
            urgency=payload.urgency,
            required_staff_count=payload.required_staff_count,
        )
        self._session.add(shift)
        self._session.flush()
        return shift

    def get_by_id(self, *, agency_id: UUID, shift_id: UUID) -> Shift | None:
        """Fetch a shift strictly scoped by `agency_id`."""
        stmt = select(Shift).where(Shift.id == shift_id, Shift.agency_id == agency_id)
        return self._session.scalar(stmt)

    def get_by_id_for_update(self, *, agency_id: UUID, shift_id: UUID) -> Shift | None:
        """Fetch and row-lock an agency-scoped shift for transactional state changes."""
        stmt = (
            select(Shift)
            .where(Shift.id == shift_id, Shift.agency_id == agency_id)
            .with_for_update()
        )
        return self._session.scalar(stmt)

    def get_by_external_ref(self, *, agency_id: UUID, external_ref: str) -> Shift | None:
        """Fetch a shift by agency-unique external reference."""
        stmt = select(Shift).where(
            Shift.agency_id == agency_id,
            Shift.external_ref == external_ref,
        )
        return self._session.scalar(stmt)

    def list_for_agency(self, agency_id: UUID, *, limit: int = 200, offset: int = 0) -> list[Shift]:
        """List shifts belonging to `agency_id`."""
        stmt = (
            select(Shift)
            .where(Shift.agency_id == agency_id)
            .order_by(Shift.start_at)
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt))

    def list_and_count_for_agency(
        self,
        agency_id: UUID,
        *,
        status: str | None = None,
        urgency: str | None = None,
        service_region: str | None = None,
        client_id: UUID | None = None,
        start_from: datetime | None = None,
        start_to: datetime | None = None,
        search: str | None = None,
        sort_by: Literal["start_at", "created_at", "urgency", "status"] = "start_at",
        sort_order: Literal["asc", "desc"] = "asc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Shift], int]:
        """Return filtered, sorted, paginated shifts and total match count."""
        filters: list[ColumnElement[bool]] = [Shift.agency_id == agency_id]
        if status is not None:
            filters.append(Shift.status == status)
        if urgency is not None:
            filters.append(Shift.urgency == urgency)
        if service_region is not None:
            filters.append(Shift.service_region == service_region)
        if client_id is not None:
            filters.append(Shift.client_id == client_id)
        if start_from is not None:
            filters.append(Shift.start_at >= start_from)
        if start_to is not None:
            filters.append(Shift.start_at <= start_to)
        if search:
            pattern = f"%{search.strip()}%"
            filters.append(
                or_(
                    Shift.external_ref.ilike(pattern),
                    Shift.service_region.ilike(pattern),
                )
            )

        total = int(
            self._session.scalar(select(func.count()).select_from(Shift).where(*filters)) or 0
        )
        sort_column = {
            "start_at": Shift.start_at,
            "created_at": Shift.created_at,
            "urgency": Shift.urgency,
            "status": Shift.status,
        }[sort_by]
        order_expr = sort_column.desc() if sort_order == "desc" else sort_column.asc()

        stmt = (
            select(Shift)
            .where(*filters)
            .order_by(order_expr, Shift.id.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt)), total

    def add_requirement(
        self, payload: ShiftRequirementCreate, *, entity_id: UUID | None = None
    ) -> ShiftRequirement:
        """Attach a skill requirement to an agency-scoped shift."""
        req = ShiftRequirement(
            id=entity_id,
            agency_id=payload.agency_id,
            shift_id=payload.shift_id,
            skill_id=payload.skill_id,
            minimum_proficiency=payload.minimum_proficiency,
            is_mandatory=payload.is_mandatory,
        )
        self._session.add(req)
        self._session.flush()
        return req

    def list_requirements(self, *, agency_id: UUID, shift_id: UUID) -> list[ShiftRequirement]:
        """List skill requirements for a shift."""
        stmt = select(ShiftRequirement).where(
            ShiftRequirement.agency_id == agency_id,
            ShiftRequirement.shift_id == shift_id,
        )
        return list(self._session.scalars(stmt))

    def create_assignment(
        self, payload: ShiftAssignmentCreate, *, entity_id: UUID | None = None
    ) -> ShiftAssignment:
        """Create a caregiver assignment for a shift."""
        assignment = ShiftAssignment(
            id=entity_id,
            agency_id=payload.agency_id,
            shift_id=payload.shift_id,
            caregiver_id=payload.caregiver_id,
            status=payload.status,
            assignment_start_at=payload.assignment_start_at,
            assignment_end_at=payload.assignment_end_at,
            proposal_version=payload.proposal_version,
            approved_by_actor=payload.approved_by_actor,
            approved_at=payload.approved_at,
            notes=payload.notes,
        )
        self._session.add(assignment)
        self._session.flush()
        return assignment

    def list_assignments_for_shift(
        self, *, agency_id: UUID, shift_id: UUID
    ) -> list[ShiftAssignment]:
        """List assignments for an agency-scoped shift."""
        stmt = select(ShiftAssignment).where(
            ShiftAssignment.agency_id == agency_id,
            ShiftAssignment.shift_id == shift_id,
        )
        return list(self._session.scalars(stmt))

    def get_assignment_by_id(
        self, *, agency_id: UUID, assignment_id: UUID
    ) -> ShiftAssignment | None:
        """Fetch a shift assignment strictly scoped by `agency_id`."""
        stmt = select(ShiftAssignment).where(
            ShiftAssignment.id == assignment_id,
            ShiftAssignment.agency_id == agency_id,
        )
        return self._session.scalar(stmt)
