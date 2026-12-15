"""Bounded, agency-scoped domain tools callable by Milestone 4 agents."""

from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.scheduling import (
    CandidateRetrievalEngine,
    DeterministicComplianceEngine,
    RetrievalBatch,
    ShiftComplianceSummary,
    SolverMode,
)
from app.repositories.event_repository import EventRepository
from app.repositories.shift_repository import ShiftRepository
from app.schemas.scheduling import SchedulingRecommendationRead
from app.services.errors import NotFoundError
from app.services.scheduling_service import SchedulingService


class BoundedSchedulingToolset:
    """Strict allowlisted tool interface separating agents from raw ORM or SQL mutations."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._shifts = ShiftRepository(session)
        self._events = EventRepository(session)
        self._retrieval = CandidateRetrievalEngine(session)
        self._compliance = DeterministicComplianceEngine()
        self._scheduling = SchedulingService(session)

    def get_shift_operational_context(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        trigger_event_id: UUID | None = None,
    ) -> dict[str, object]:
        """Read-only inspection of shift status, staffing counts, and recent cancellation event."""
        shift = self._shifts.get_by_id(agency_id=agency_id, shift_id=shift_id)
        if shift is None:
            raise NotFoundError("Shift not found")

        assignments = self._shifts.list_assignments_for_shift(
            agency_id=agency_id, shift_id=shift_id
        )
        confirmed_count = sum(1 for a in assignments if a.status == "confirmed")
        proposed_count = sum(1 for a in assignments if a.status == "proposed")
        cancelled_assignment_count = sum(1 for a in assignments if a.status == "cancelled")

        target_event = None
        if trigger_event_id is not None:
            target_event = self._events.get_by_id(agency_id=agency_id, event_id=trigger_event_id)
        if target_event is None:
            events = self._events.list_for_shift(agency_id=agency_id, shift_id=shift_id)
            target_event = events[-1] if events else None

        return {
            "shift_id": shift.id,
            "agency_id": shift.agency_id,
            "external_ref": shift.external_ref,
            "shift_status": shift.status,
            "urgency": shift.urgency,
            "required_staff_count": shift.required_staff_count,
            "confirmed_staff_count": confirmed_count,
            "proposed_staff_count": proposed_count,
            "cancelled_assignment_count": cancelled_assignment_count,
            "shift_version": shift.version,
            "service_region": shift.service_region,
            "start_at": shift.start_at,
            "end_at": shift.end_at,
            "event_id": target_event.id if target_event is not None else None,
            "event_type": target_event.event_type if target_event is not None else None,
            "event_payload": dict(target_event.event_payload) if target_event is not None else {},
        }

    def retrieve_shift_candidates(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
    ) -> RetrievalBatch:
        """Execute agency-scoped SQL candidate retrieval without mutating operational records."""
        return self._retrieval.retrieve_for_shift(
            agency_id=agency_id,
            shift_id=shift_id,
            include_all_for_audit=False,
        )

    def validate_shift_candidates(
        self,
        *,
        batch: RetrievalBatch,
    ) -> ShiftComplianceSummary:
        """Run deterministic 9-rule compliance engine on retrieved single-shift candidates."""
        return self._compliance.evaluate_shift(
            shift=batch.shift,
            candidates=batch.retrieved_candidates,
            batch_mode=False,
        )

    def generate_shift_proposal(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        actor_id: str,
        solver_mode: SolverMode = "ortools_cpsat",
        persist: bool = True,
        source_workflow_id: UUID | None = None,
    ) -> SchedulingRecommendationRead:
        """Persist a proposal-only `SchedulingRecommendation` snapshot (never ShiftAssignment)."""
        return self._scheduling.generate_shift_recommendation(
            agency_id=agency_id,
            shift_id=shift_id,
            actor_id=actor_id,
            solver_mode=solver_mode,
            persist=persist,
            source_workflow_id=source_workflow_id,
        )
