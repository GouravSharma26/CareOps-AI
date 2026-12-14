"""Agency-scoped shift, requirement, and assignment persistence repository."""

from uuid import UUID

from sqlalchemy import select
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
