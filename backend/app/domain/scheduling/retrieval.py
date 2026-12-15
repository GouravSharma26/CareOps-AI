"""Agency-scoped PostgreSQL Candidate Retrieval Engine for Milestone 3 scheduling."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from time import perf_counter
from typing import Any, cast
from uuid import UUID

from sqlalchemy import DateTime, Uuid, and_, column, exists, func, or_, select, union_all, values
from sqlalchemy.orm import Session, selectinload

from app.domain.scheduling.types import (
    CaregiverCandidateSnapshot,
    ExistingAssignmentSpan,
    RetrievalBatch,
    ShiftSchedulingContext,
    SkillRequirementSpec,
    resolve_shift_credential_specs,
)
from app.domain.scheduling.week_time import compute_agency_week_bounds
from app.models.agency import Agency
from app.models.availability import CaregiverAvailability
from app.models.caregiver import Caregiver
from app.models.scheduling import ShiftCredentialRequirement
from app.models.shift import Shift, ShiftAssignment, ShiftRequirement
from app.services.errors import NotFoundError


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
        """Retrieve candidate caregivers for `shift_id` using PostgreSQL coarse filters."""
        t0 = perf_counter()
        batches = self.retrieve_for_shifts(
            agency_id=agency_id,
            shift_ids=[shift_id],
            include_all_for_audit=include_all_for_audit,
        )
        batch = batches[shift_id]
        elapsed_ms = (perf_counter() - t0) * 1000.0
        return RetrievalBatch(
            shift=batch.shift,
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
        """Batch-retrieve shift contexts and narrowed candidate snapshots from PostgreSQL."""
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

        total_agency_caregivers = int(
            self._session.scalar(
                select(func.count()).select_from(Caregiver).where(Caregiver.agency_id == agency_id)
            )
            or 0
        )

        # Narrow candidates directly in SQL when include_all_for_audit=False so excluded
        # caregivers' skill/credential/availability relationship graphs are never materialized.
        if include_all_for_audit:
            caregiver_stmt = (
                select(Caregiver)
                .where(Caregiver.agency_id == agency_id)
                .order_by(Caregiver.synthetic_code.asc())
                .options(
                    selectinload(Caregiver.skills),
                    selectinload(Caregiver.credentials),
                    selectinload(Caregiver.availability_windows),
                )
            )
            candidate_caregivers = list(self._session.scalars(caregiver_stmt))
            active_agency_caregivers = sum(
                1 for cg in candidate_caregivers if cg.status == "active"
            )
        else:
            active_agency_caregivers = int(
                self._session.scalar(
                    select(func.count())
                    .select_from(Caregiver)
                    .where(Caregiver.agency_id == agency_id, Caregiver.status == "active")
                )
                or 0
            )
            avail_overlap_clauses = [
                and_(
                    CaregiverAvailability.end_at > ctx.start_at,
                    CaregiverAvailability.start_at < ctx.end_at,
                )
                for ctx in shift_contexts.values()
            ]
            has_any_avail = exists(
                select(CaregiverAvailability.id).where(
                    CaregiverAvailability.agency_id == agency_id,
                    CaregiverAvailability.caregiver_id == Caregiver.id,
                    CaregiverAvailability.availability_status.in_(("available", "preferred")),
                    or_(*avail_overlap_clauses),
                )
            )
            coarse_stmt = (
                select(Caregiver.id)
                .where(
                    Caregiver.agency_id == agency_id,
                    Caregiver.status == "active",
                    has_any_avail,
                )
                .order_by(Caregiver.synthetic_code.asc())
            )
            if len(shift_ids) == 1:
                only_ctx = shift_contexts[shift_ids[0]]
                if only_ctx.active_assignment_caregiver_ids:
                    coarse_stmt = coarse_stmt.where(
                        Caregiver.id.not_in(only_ctx.active_assignment_caregiver_ids)
                    )

            narrowed_ids = list(self._session.scalars(coarse_stmt))
            if narrowed_ids:
                candidate_caregivers = list(
                    self._session.scalars(
                        select(Caregiver)
                        .where(Caregiver.agency_id == agency_id, Caregiver.id.in_(narrowed_ids))
                        .order_by(Caregiver.synthetic_code.asc())
                        .options(
                            selectinload(Caregiver.skills),
                            selectinload(Caregiver.credentials),
                            selectinload(Caregiver.availability_windows),
                        )
                    )
                )
            else:
                candidate_caregivers = []

        narrowed_cg_ids = [cg.id for cg in candidate_caregivers]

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

        assignments_by_cg: dict[UUID, list[ExistingAssignmentSpan]] = defaultdict(list)
        if narrowed_cg_ids:
            schedule_rows = list(
                self._session.execute(
                    select(ShiftAssignment, Shift.client_id, Shift.service_region)
                    .join(Shift, ShiftAssignment.shift_id == Shift.id)
                    .where(
                        ShiftAssignment.agency_id == agency_id,
                        ShiftAssignment.caregiver_id.in_(narrowed_cg_ids),
                        ShiftAssignment.status.in_(("confirmed", "completed")),
                        ShiftAssignment.assignment_end_at > min_week_start,
                        ShiftAssignment.assignment_start_at < max_week_end,
                    )
                ).all()
            )
            for assign_row, shift_client_id, shift_region in schedule_rows:
                assignments_by_cg[assign_row.caregiver_id].append(
                    ExistingAssignmentSpan(
                        assignment_id=assign_row.id,
                        shift_id=assign_row.shift_id,
                        client_id=shift_client_id,
                        status=assign_row.status,
                        start_at=assign_row.assignment_start_at,
                        end_at=assign_row.assignment_end_at,
                        service_region=shift_region,
                    )
                )

        # Separate cross-week nearest preceding & following confirmed/completed spans
        # per `(target_shift_id, caregiver_id)` so Sunday->Monday and next-week sequential
        # travel boundaries are never clipped by weekly-hour query bounds.
        adjacent_by_shift_cg: dict[tuple[UUID, UUID], list[ExistingAssignmentSpan]] = defaultdict(
            list
        )
        if narrowed_cg_ids and shift_contexts:
            target_rows = [
                (ctx.shift_id, ctx.start_at, ctx.end_at) for ctx in shift_contexts.values()
            ]
            targets_cte = (
                values(
                    column("target_shift_id", Uuid(as_uuid=True)),
                    column("target_start_at", DateTime(timezone=True)),
                    column("target_end_at", DateTime(timezone=True)),
                    name="target_shifts",
                )
                .data(target_rows)
                .cte("target_shifts_cte")
            )

            prior_inner = (
                select(
                    targets_cte.c.target_shift_id.label("target_shift_id"),
                    ShiftAssignment.id.label("assignment_id"),
                    ShiftAssignment.shift_id.label("shift_id"),
                    ShiftAssignment.caregiver_id.label("caregiver_id"),
                    Shift.client_id.label("client_id"),
                    ShiftAssignment.status.label("status"),
                    ShiftAssignment.assignment_start_at.label("assignment_start_at"),
                    ShiftAssignment.assignment_end_at.label("assignment_end_at"),
                    Shift.service_region.label("service_region"),
                    func.row_number()
                    .over(
                        partition_by=(targets_cte.c.target_shift_id, ShiftAssignment.caregiver_id),
                        order_by=(
                            ShiftAssignment.assignment_end_at.desc(),
                            ShiftAssignment.id.asc(),
                        ),
                    )
                    .label("rn"),
                )
                .select_from(ShiftAssignment)
                .join(
                    Shift,
                    and_(
                        ShiftAssignment.shift_id == Shift.id,
                        Shift.agency_id == ShiftAssignment.agency_id,
                    ),
                )
                .join(
                    targets_cte,
                    ShiftAssignment.assignment_end_at <= targets_cte.c.target_start_at,
                )
                .where(
                    ShiftAssignment.agency_id == agency_id,
                    ShiftAssignment.caregiver_id.in_(narrowed_cg_ids),
                    ShiftAssignment.status.in_(("confirmed", "completed")),
                )
            ).subquery("prior_ranked")

            next_inner = (
                select(
                    targets_cte.c.target_shift_id.label("target_shift_id"),
                    ShiftAssignment.id.label("assignment_id"),
                    ShiftAssignment.shift_id.label("shift_id"),
                    ShiftAssignment.caregiver_id.label("caregiver_id"),
                    Shift.client_id.label("client_id"),
                    ShiftAssignment.status.label("status"),
                    ShiftAssignment.assignment_start_at.label("assignment_start_at"),
                    ShiftAssignment.assignment_end_at.label("assignment_end_at"),
                    Shift.service_region.label("service_region"),
                    func.row_number()
                    .over(
                        partition_by=(targets_cte.c.target_shift_id, ShiftAssignment.caregiver_id),
                        order_by=(
                            ShiftAssignment.assignment_start_at.asc(),
                            ShiftAssignment.id.asc(),
                        ),
                    )
                    .label("rn"),
                )
                .select_from(ShiftAssignment)
                .join(
                    Shift,
                    and_(
                        ShiftAssignment.shift_id == Shift.id,
                        Shift.agency_id == ShiftAssignment.agency_id,
                    ),
                )
                .join(
                    targets_cte,
                    ShiftAssignment.assignment_start_at >= targets_cte.c.target_end_at,
                )
                .where(
                    ShiftAssignment.agency_id == agency_id,
                    ShiftAssignment.caregiver_id.in_(narrowed_cg_ids),
                    ShiftAssignment.status.in_(("confirmed", "completed")),
                )
            ).subquery("next_ranked")

            prior_top = select(
                prior_inner.c.target_shift_id,
                prior_inner.c.assignment_id,
                prior_inner.c.shift_id,
                prior_inner.c.caregiver_id,
                prior_inner.c.client_id,
                prior_inner.c.status,
                prior_inner.c.assignment_start_at,
                prior_inner.c.assignment_end_at,
                prior_inner.c.service_region,
            ).where(prior_inner.c.rn == 1)

            next_top = select(
                next_inner.c.target_shift_id,
                next_inner.c.assignment_id,
                next_inner.c.shift_id,
                next_inner.c.caregiver_id,
                next_inner.c.client_id,
                next_inner.c.status,
                next_inner.c.assignment_start_at,
                next_inner.c.assignment_end_at,
                next_inner.c.service_region,
            ).where(next_inner.c.rn == 1)

            adj_rows = self._session.execute(union_all(prior_top, next_top)).all()
            for row in adj_rows:
                t_shift_id = cast(UUID, row[0])
                a_id = cast(UUID, row[1])
                ex_shift_id = cast(UUID, row[2])
                cg_id = cast(UUID, row[3])
                c_id = cast(UUID | None, row[4])
                a_status = str(row[5])
                a_start = cast(datetime, row[6])
                a_end = cast(datetime, row[7])
                s_reg = str(row[8])
                adjacent_by_shift_cg[(t_shift_id, cg_id)].append(
                    ExistingAssignmentSpan(
                        assignment_id=a_id,
                        shift_id=ex_shift_id,
                        client_id=c_id,
                        status=a_status,
                        start_at=a_start,
                        end_at=a_end,
                        service_region=s_reg,
                    )
                )

        # Continuity visits: strictly confirmed/completed shifts ending at/before target start_at
        target_client_ids = {ctx.client_id for ctx in shift_contexts.values()}
        max_shift_start = max(ctx.start_at for ctx in shift_contexts.values())
        continuity_events: list[tuple[UUID, UUID, UUID, datetime]] = []
        if narrowed_cg_ids and target_client_ids:
            continuity_events = list(
                self._session.execute(
                    select(
                        ShiftAssignment.caregiver_id,
                        ShiftAssignment.shift_id,
                        Shift.client_id,
                        ShiftAssignment.assignment_end_at,
                    )
                    .join(Shift, ShiftAssignment.shift_id == Shift.id)
                    .where(
                        ShiftAssignment.agency_id == agency_id,
                        ShiftAssignment.caregiver_id.in_(narrowed_cg_ids),
                        ShiftAssignment.status.in_(("confirmed", "completed")),
                        Shift.client_id.in_(target_client_ids),
                        ShiftAssignment.assignment_end_at <= max_shift_start,
                    )
                ).all()
            )

        continuity_by_cg_client: dict[tuple[UUID, UUID], list[tuple[UUID, datetime]]] = defaultdict(
            list
        )
        for cg_id, ex_shift_id, client_id, ex_end_at in continuity_events:
            continuity_by_cg_client[(cg_id, client_id)].append((ex_shift_id, ex_end_at))

        # Build base CaregiverCandidateSnapshot objects once across batch
        base_snapshots: dict[UUID, CaregiverCandidateSnapshot] = {}
        windows_by_cg: dict[UUID, list[CaregiverAvailability]] = {}
        for cg in candidate_caregivers:
            windows_by_cg[cg.id] = list(cg.availability_windows)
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
            base_snapshots[cg.id] = CaregiverCandidateSnapshot(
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
                client_continuity_visits={},
            )

        elapsed_ms = (perf_counter() - t0) * 1000.0
        inactive_count = max(0, total_agency_caregivers - active_agency_caregivers)

        batches: dict[UUID, RetrievalBatch] = {}
        for sid, ctx in shift_contexts.items():
            excluded: dict[str, int] = defaultdict(int)
            retrieved: list[CaregiverCandidateSnapshot] = []

            if not include_all_for_audit:
                if inactive_count > 0:
                    excluded["inactive_or_on_leave"] = inactive_count
                sql_skipped_active = max(0, active_agency_caregivers - len(candidate_caregivers))
                if len(shift_ids) == 1 and ctx.active_assignment_caregiver_ids:
                    active_skipped = min(
                        sql_skipped_active, len(ctx.active_assignment_caregiver_ids)
                    )
                    if active_skipped > 0:
                        excluded["already_active_on_shift"] = active_skipped
                    remaining_sql_skipped = max(0, sql_skipped_active - active_skipped)
                else:
                    remaining_sql_skipped = sql_skipped_active
                if remaining_sql_skipped > 0:
                    excluded["no_overlapping_availability"] += remaining_sql_skipped

            for cg in candidate_caregivers:
                snap = base_snapshots[cg.id]
                shift_continuity = sum(
                    1
                    for ex_sid, ex_end in continuity_by_cg_client.get((cg.id, ctx.client_id), [])
                    if ex_end <= ctx.start_at and ex_sid != ctx.shift_id
                )
                per_shift_snap = replace(
                    snap,
                    client_continuity_visits={ctx.client_id: shift_continuity}
                    if shift_continuity > 0
                    else {},
                    adjacent_assignments=list(adjacent_by_shift_cg.get((ctx.shift_id, cg.id), [])),
                )

                if include_all_for_audit:
                    retrieved.append(per_shift_snap)
                    continue

                if per_shift_snap.caregiver_id in ctx.active_assignment_caregiver_ids:
                    excluded["already_active_on_shift"] += 1
                    continue
                if not _has_candidate_availability_overlap(
                    windows=windows_by_cg[cg.id],
                    start_at=ctx.start_at,
                    end_at=ctx.end_at,
                ):
                    excluded["no_overlapping_availability"] += 1
                    continue
                retrieved.append(per_shift_snap)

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

        cred_specs = resolve_shift_credential_specs(
            agency_settings=agency.settings_json,
            explicit_requirements=[(cr.credential_type, cr.is_mandatory) for cr in cred_reqs],
        )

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
