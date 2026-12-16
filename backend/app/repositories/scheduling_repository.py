"""Agency-scoped persistence repository for shift credential policies and recommendations."""

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.agency import Agency
from app.models.scheduling import SchedulingRecommendation, ShiftCredentialRequirement
from app.models.shift import Shift, ShiftRequirement


class SchedulingRepository:
    """Data access for `shift_credential_requirements` and `scheduling_recommendations`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_agency_for_share(self, *, agency_id: UUID) -> Agency | None:
        """Acquire shared PostgreSQL lock on Agency row to synchronize policy edits."""
        stmt = select(Agency).where(Agency.id == agency_id).with_for_update(read=True)
        return self._session.scalar(stmt)

    def lock_agency_for_update(self, *, agency_id: UUID) -> Agency | None:
        """Acquire exclusive PostgreSQL row lock on Agency before mutating scheduling policy."""
        stmt = select(Agency).where(Agency.id == agency_id).with_for_update()
        return self._session.scalar(stmt)

    def lock_shifts_for_update(self, *, agency_id: UUID, shift_ids: list[UUID]) -> list[Shift]:
        """Acquire deterministic `FOR UPDATE` row locks on shifts to serialize persistence."""
        unique_ids = sorted(set(shift_ids), key=str)
        if not unique_ids:
            return []
        stmt = (
            select(Shift)
            .where(Shift.agency_id == agency_id, Shift.id.in_(unique_ids))
            .order_by(Shift.id.asc())
            .with_for_update()
        )
        return list(self._session.scalars(stmt))

    def add_credential_requirement(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        credential_type: str,
        is_mandatory: bool = True,
    ) -> ShiftCredentialRequirement:
        """Attach an explicit credential policy row to an agency-scoped shift."""
        row = ShiftCredentialRequirement(
            agency_id=agency_id,
            shift_id=shift_id,
            credential_type=credential_type.strip(),
            is_mandatory=is_mandatory,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def list_credential_requirements(
        self, *, agency_id: UUID, shift_id: UUID
    ) -> list[ShiftCredentialRequirement]:
        """List explicit credential requirements for an agency-scoped shift."""
        stmt = (
            select(ShiftCredentialRequirement)
            .where(
                ShiftCredentialRequirement.agency_id == agency_id,
                ShiftCredentialRequirement.shift_id == shift_id,
            )
            .order_by(ShiftCredentialRequirement.credential_type.asc())
        )
        return list(self._session.scalars(stmt))

    def list_skill_requirements(self, *, agency_id: UUID, shift_id: UUID) -> list[ShiftRequirement]:
        """List explicit skill requirements for an agency-scoped shift."""
        stmt = (
            select(ShiftRequirement)
            .where(
                ShiftRequirement.agency_id == agency_id,
                ShiftRequirement.shift_id == shift_id,
            )
            .order_by(ShiftRequirement.skill_id.asc())
        )
        return list(self._session.scalars(stmt))

    def list_open_shift_ids(self, *, agency_id: UUID) -> list[UUID]:
        """Return shift IDs needing recovery coverage within `agency_id`."""
        stmt = (
            select(Shift.id)
            .where(
                Shift.agency_id == agency_id,
                Shift.status.in_(("uncovered", "scheduled", "in_recovery")),
            )
            .order_by(Shift.start_at.asc(), Shift.id.asc())
        )
        return list(self._session.scalars(stmt))

    def supersede_active_recommendations(self, *, agency_id: UUID, shift_id: UUID) -> int:
        """Mark prior unreviewed recommendations for `shift_id` as superseded."""
        stmt = (
            update(SchedulingRecommendation)
            .where(
                SchedulingRecommendation.agency_id == agency_id,
                SchedulingRecommendation.shift_id == shift_id,
                SchedulingRecommendation.status.in_(
                    ("proposed", "partial", "uncovered", "infeasible")
                ),
            )
            .values(status="superseded")
        )
        result = self._session.execute(stmt)
        self._session.flush()
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    def supersede_active_recommendations_for_agency(self, *, agency_id: UUID) -> int:
        """Mark all unreviewed agency recommendations superseded after agency-wide policy edit."""
        stmt = (
            update(SchedulingRecommendation)
            .where(
                SchedulingRecommendation.agency_id == agency_id,
                SchedulingRecommendation.status.in_(
                    ("proposed", "partial", "uncovered", "infeasible")
                ),
            )
            .values(status="superseded")
        )
        result = self._session.execute(stmt)
        self._session.flush()
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    def get_by_source_workflow_id(
        self,
        *,
        agency_id: UUID,
        source_workflow_id: UUID,
    ) -> SchedulingRecommendation | None:
        """Return any recommendation already persisted for `source_workflow_id`."""
        return self._session.scalar(
            select(SchedulingRecommendation).where(
                SchedulingRecommendation.agency_id == agency_id,
                SchedulingRecommendation.source_workflow_id == source_workflow_id,
            )
        )

    def create_recommendation(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        batch_run_id: UUID | None,
        solver_mode: str,
        solver_termination_status: str,
        coverage_outcome: str,
        status: str,
        shift_version_snapshot: int,
        credential_policy_hash: str,
        scheduling_policy_fingerprint: str,
        required_slots: int,
        filled_slots: int,
        objective_value: int | None,
        objective_breakdown_json: dict[str, object],
        compliance_summary_json: dict[str, object],
        recommendations_json: dict[str, object],
        infeasibility_reason: str | None,
        explanation_summary: str,
        runtime_ms: float,
        created_by_actor: str,
        source_workflow_id: UUID | None = None,
    ) -> SchedulingRecommendation:
        """Persist a read-only coordinator proposal snapshot (never mutates ShiftAssignment)."""
        row = SchedulingRecommendation(
            agency_id=agency_id,
            shift_id=shift_id,
            batch_run_id=batch_run_id,
            source_workflow_id=source_workflow_id,
            solver_mode=solver_mode,
            solver_termination_status=solver_termination_status,
            coverage_outcome=coverage_outcome,
            status=status,
            shift_version_snapshot=shift_version_snapshot,
            credential_policy_hash=credential_policy_hash,
            scheduling_policy_fingerprint=scheduling_policy_fingerprint,
            required_slots=required_slots,
            filled_slots=filled_slots,
            objective_value=objective_value,
            objective_breakdown_json=objective_breakdown_json,
            compliance_summary_json=compliance_summary_json,
            recommendations_json=recommendations_json,
            infeasibility_reason=infeasibility_reason,
            explanation_summary=explanation_summary,
            runtime_ms=runtime_ms,
            created_by_actor=created_by_actor,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def list_recommendations_for_shift(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[SchedulingRecommendation], int]:
        """List persisted recommendation snapshots for a shift newest first."""
        filters = [
            SchedulingRecommendation.agency_id == agency_id,
            SchedulingRecommendation.shift_id == shift_id,
        ]
        total = int(
            self._session.scalar(
                select(func.count()).select_from(SchedulingRecommendation).where(*filters)
            )
            or 0
        )
        stmt = (
            select(SchedulingRecommendation)
            .where(*filters)
            .order_by(
                SchedulingRecommendation.created_at.desc(), SchedulingRecommendation.id.desc()
            )
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt)), total

    def get_recommendation_by_id(
        self,
        *,
        agency_id: UUID,
        recommendation_id: UUID,
    ) -> SchedulingRecommendation | None:
        """Return one agency-scoped recommendation snapshot by ID."""
        stmt = select(SchedulingRecommendation).where(
            SchedulingRecommendation.agency_id == agency_id,
            SchedulingRecommendation.id == recommendation_id,
        )
        return self._session.scalar(stmt)
