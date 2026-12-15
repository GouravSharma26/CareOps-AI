"""Agency-scoped PostgreSQL Candidate Retrieval Engine for Milestone 3 scheduling."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta, tzinfo
from time import perf_counter
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.domain.scheduling.types import (
    DEFAULT_BASELINE_CREDENTIALS,
    CaregiverCandidateSnapshot,
    CredentialRequirementSpec,
    ExistingAssignmentSpan,
    RetrievalBatch,
    ShiftSchedulingContext,
    SkillRequirementSpec,
)
from app.models.agency import Agency
from app.models.availability import CaregiverAvailability
from app.models.caregiver import Caregiver
from app.models.scheduling import ShiftCredentialRequirement
from app.models.shift import Shift, ShiftAssignment, ShiftRequirement
from app.services.errors import NotFoundError


def compute_agency_week_bounds(
    *,
    reference_utc: datetime,
    agency_timezone: str,
) -> tuple[datetime, datetime]:
    """Return `[week_start_utc, week_end_utc)` for the agency-local Monday-Sunday week."""
    tz: tzinfo
    try:
        tz = ZoneInfo(agency_timezone)
    except ZoneInfoNotFoundError:
        tz = UTC
    local_dt = reference_utc.astimezone(tz)
    monday_date = local_dt.date() - timedelta(days=local_dt.weekday())
    week_start_local = datetime(
        monday_date.year, monday_date.month, monday_date.day, 0, 0, 0, tzinfo=tz
    )
    week_end_local = week_start_local + timedelta(days=7)
    return week_start_local.astimezone(UTC), week_end_local.astimezone(UTC)


class CandidateRetrievalEngine:
    """Retrieves agency-scoped caregiver snapshots and shift facts from PostgreSQL."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load_shift_context(self, *, agency_id: UUID, shift_id: UUID) -> ShiftSchedulingContext:
        """Load an agency-scoped shift together with requirements, credentials, and active slots."""
        agency = self._session.get(Agency, agency_id)
        if agency is None:
            raise NotFoundError("Agency not found")

        stmt = (
            select(Shift)
            .where(Shift.id == shift_id, Shift.agency_id == agency_id)
            .options(
                selectinload(Shift.requirements).selectinload(ShiftRequirement.skill),
                selectinload(Shift.assignments),
            )
        )
        shift = self._session.scalar(stmt)
        if shift is None:
            raise NotFoundError("Shift not found")

        cred_req_rows = list(
            self._session.scalars(
                select(ShiftCredentialRequirement).where(
                    ShiftCredentialRequirement.agency_id == agency_id,
                    ShiftCredentialRequirement.shift_id == shift_id,
                )
            )
        )
        return self._build_shift_context(agency=agency, shift=shift, cred_reqs=cred_req_rows)

    def retrieve_for_shift(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        include_all_for_audit: bool = False,
    ) -> RetrievalBatch:
        """Retrieve candidate caregivers for `shift_id` using agency-scoped DB filters."""
        t0 = perf_counter()
        shift_ctx = self.load_shift_context(agency_id=agency_id, shift_id=shift_id)
        batches = self.retrieve_for_shifts(
            agency_id=agency_id,
            shift_ids=[shift_id],
            include_all_for_audit=include_all_for_audit,
        )
        batch = batches[shift_id]
        elapsed_ms = (perf_counter() - t0) * 1000.0
        return RetrievalBatch(
            shift=shift_ctx,
            retrieved_candidates=batch.retrieved_candidates,
            total_agency_caregivers=batch.total_agency_caregivers,
            excluded_by_pre_filter=batch.excluded_by_pre_filter,
            retrieval_ms=elapsed_ms,
        )

    def retrieve_for_shifts(
        self,
        *,
        agency_id: UUID,
        shift_ids: list[UUID],
        include_all_for_audit: bool = False,
    ) -> dict[UUID, RetrievalBatch]:
        """Batch-retrieve shift contexts and candidate snapshots for a set of agency shifts."""
        if not shift_ids:
            return {}

        t0 = perf_counter()
        agency = self._session.get(Agency, agency_id)
        if agency is None:
            raise NotFoundError("Agency not found")

        shifts = list(
            self._session.scalars(
                select(Shift)
                .where(Shift.agency_id == agency_id, Shift.id.in_(shift_ids))
                .options(
                    selectinload(Shift.requirements).selectinload(ShiftRequirement.skill),
                    selectinload(Shift.assignments),
                )
            )
        )
        shift_map = {s.id: s for s in shifts}
        for sid in shift_ids:
            if sid not in shift_map:
                raise NotFoundError(f"Shift {sid} not found")

        cred_reqs_all = list(
            self._session.scalars(
                select(ShiftCredentialRequirement).where(
                    ShiftCredentialRequirement.agency_id == agency_id,
                    ShiftCredentialRequirement.shift_id.in_(shift_ids),
                )
            )
        )
        cred_reqs_by_shift: dict[UUID, list[ShiftCredentialRequirement]] = defaultdict(list)
        for cr in cred_reqs_all:
            cred_reqs_by_shift[cr.shift_id].append(cr)

        shift_contexts: dict[UUID, ShiftSchedulingContext] = {
            sid: self._build_shift_context(
                agency=agency,
                shift=shift_map[sid],
                cred_reqs=cred_reqs_by_shift[sid],
            )
            for sid in shift_ids
        }

        all_caregivers = list(
            self._session.scalars(
                select(Caregiver)
                .where(Caregiver.agency_id == agency_id)
                .order_by(Caregiver.synthetic_code.asc())
                .options(
                    selectinload(Caregiver.skills),
                    selectinload(Caregiver.credentials),
                    selectinload(Caregiver.availability_windows),
                )
            )
        )
        total_agency_caregivers = len(all_caregivers)

        # Compute bounding week/schedule range across all requested shifts for one query.
        min_week_start = min(
            compute_agency_week_bounds(
                reference_utc=ctx.start_at, agency_timezone=ctx.agency_timezone
            )[0]
            for ctx in shift_contexts.values()
        )
        max_week_end = max(
            compute_agency_week_bounds(
                reference_utc=ctx.end_at, agency_timezone=ctx.agency_timezone
            )[1]
            for ctx in shift_contexts.values()
        )

        schedule_rows = list(
            self._session.execute(
                select(ShiftAssignment, Shift.client_id)
                .join(Shift, ShiftAssignment.shift_id == Shift.id)
                .where(
                    ShiftAssignment.agency_id == agency_id,
                    ShiftAssignment.status.in_(("confirmed", "completed")),
                    ShiftAssignment.assignment_end_at > min_week_start,
                    ShiftAssignment.assignment_start_at < max_week_end,
                )
            ).all()
        )
        assignments_by_cg: dict[UUID, list[ExistingAssignmentSpan]] = defaultdict(list)
        for assign_row, shift_client_id in schedule_rows:
            assignments_by_cg[assign_row.caregiver_id].append(
                ExistingAssignmentSpan(
                    assignment_id=assign_row.id,
                    shift_id=assign_row.shift_id,
                    client_id=shift_client_id,
                    status=assign_row.status,
                    start_at=assign_row.assignment_start_at,
                    end_at=assign_row.assignment_end_at,
                )
            )

        target_client_ids = {ctx.client_id for ctx in shift_contexts.values()}
        continuity_rows = list(
            self._session.execute(
                select(ShiftAssignment.caregiver_id, Shift.client_id)
                .join(Shift, ShiftAssignment.shift_id == Shift.id)
                .where(
                    ShiftAssignment.agency_id == agency_id,
                    ShiftAssignment.status.in_(("confirmed", "completed")),
                    Shift.client_id.in_(target_client_ids),
                )
            ).all()
        )
        continuity_by_cg: dict[UUID, dict[UUID, int]] = defaultdict(lambda: defaultdict(int))
        for cg_id, client_id in continuity_rows:
            continuity_by_cg[cg_id][client_id] += 1

        # Build CaregiverCandidateSnapshot objects once across batch
        snapshots: dict[UUID, CaregiverCandidateSnapshot] = {}
        for cg in all_caregivers:
            creds_by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for cred in cg.credentials:
                creds_by_type[cred.credential_type].append(
                    {
                        "id": cred.id,
                        "credential_type": cred.credential_type,
                        "status": cred.status,
                        "issued_at": cred.issued_at,
                        "expires_at": cred.expires_at,
                        "invalidated_at": cred.invalidated_at,
                        "invalidation_reason": cred.invalidation_reason,
                    }
                )
            windows = [
                {
                    "id": w.id,
                    "start_at": w.start_at,
                    "end_at": w.end_at,
                    "availability_status": w.availability_status,
                }
                for w in sorted(cg.availability_windows, key=lambda item: item.start_at)
            ]
            snapshots[cg.id] = CaregiverCandidateSnapshot(
                caregiver_id=cg.id,
                agency_id=cg.agency_id,
                synthetic_code=cg.synthetic_code,
                display_name=cg.display_name,
                status=cg.status,
                home_region=cg.home_region,
                max_weekly_minutes=cg.max_weekly_minutes,
                skills_by_id={link.skill_id: link.proficiency for link in cg.skills},
                verified_skills_by_id={
                    link.skill_id: (link.verified_at is not None) for link in cg.skills
                },
                credentials_by_type=dict(creds_by_type),
                availability_windows=windows,
                existing_assignments=list(assignments_by_cg[cg.id]),
                client_continuity_visits=dict(continuity_by_cg[cg.id]),
            )

        elapsed_ms = (perf_counter() - t0) * 1000.0
        batches: dict[UUID, RetrievalBatch] = {}
        for sid, ctx in shift_contexts.items():
            excluded: dict[str, int] = defaultdict(int)
            retrieved: list[CaregiverCandidateSnapshot] = []

            # Indexed coarse pre-filter in SQL/Python preserving 100% recall on hard-eligible
            # caregivers unless `include_all_for_audit=True` (exhaustive ground-truth mode).
            for cg in all_caregivers:
                snap = snapshots[cg.id]
                if include_all_for_audit:
                    retrieved.append(snap)
                    continue

                if snap.status != "active":
                    excluded["inactive_or_on_leave"] += 1
                    continue
                if snap.caregiver_id in ctx.active_assignment_caregiver_ids:
                    excluded["already_active_on_shift"] += 1
                    continue
                if not _has_candidate_availability_overlap(
                    windows=cg.availability_windows,
                    start_at=ctx.start_at,
                    end_at=ctx.end_at,
                ):
                    excluded["no_overlapping_availability"] += 1
                    continue
                retrieved.append(snap)

            batches[sid] = RetrievalBatch(
                shift=ctx,
                retrieved_candidates=retrieved,
                total_agency_caregivers=total_agency_caregivers,
                excluded_by_pre_filter=dict(excluded),
                retrieval_ms=elapsed_ms / max(1, len(shift_ids)),
            )

        return batches

    def _build_shift_context(
        self,
        *,
        agency: Agency,
        shift: Shift,
        cred_reqs: list[ShiftCredentialRequirement],
    ) -> ShiftSchedulingContext:
        duration_minutes = int((shift.end_at - shift.start_at).total_seconds() // 60)
        confirmed_count = sum(1 for a in shift.assignments if a.status == "confirmed")
        active_cgs = frozenset(
            a.caregiver_id for a in shift.assignments if a.status in ("proposed", "confirmed")
        )
        skill_specs = [
            SkillRequirementSpec(
                skill_id=req.skill_id,
                skill_code=req.skill.code if req.skill is not None else str(req.skill_id),
                skill_name=req.skill.name if req.skill is not None else str(req.skill_id),
                minimum_proficiency=req.minimum_proficiency,
                is_mandatory=req.is_mandatory,
            )
            for req in shift.requirements
        ]

        if cred_reqs:
            cred_specs = [
                CredentialRequirementSpec(
                    credential_type=cr.credential_type,
                    is_mandatory=cr.is_mandatory,
                )
                for cr in cred_reqs
            ]
        else:
            default_creds = agency.settings_json.get("required_credentials")
            if isinstance(default_creds, list) and all(isinstance(x, str) for x in default_creds):
                baseline_types = tuple(default_creds)
            else:
                baseline_types = DEFAULT_BASELINE_CREDENTIALS
            cred_specs = [
                CredentialRequirementSpec(credential_type=ct, is_mandatory=True)
                for ct in baseline_types
            ]

        return ShiftSchedulingContext(
            shift_id=shift.id,
            agency_id=shift.agency_id,
            agency_timezone=agency.timezone,
            agency_settings=dict(agency.settings_json or {}),
            client_id=shift.client_id,
            external_ref=shift.external_ref,
            start_at=shift.start_at,
            end_at=shift.end_at,
            duration_minutes=duration_minutes,
            service_region=shift.service_region,
            status=shift.status,
            urgency=shift.urgency,
            required_staff_count=shift.required_staff_count,
            confirmed_staff_count=confirmed_count,
            remaining_slots=max(0, shift.required_staff_count - confirmed_count),
            shift_version=shift.version,
            skill_requirements=skill_specs,
            credential_requirements=cred_specs,
            active_assignment_caregiver_ids=active_cgs,
        )


def _has_candidate_availability_overlap(
    *,
    windows: list[CaregiverAvailability],
    start_at: datetime,
    end_at: datetime,
) -> bool:
    return any(
        w.availability_status in ("available", "preferred")
        and w.end_at > start_at
        and w.start_at < end_at
        for w in windows
    )
