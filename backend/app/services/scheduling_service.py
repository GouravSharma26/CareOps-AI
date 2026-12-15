"""Explainable Scheduling Recommendation Service (proposes only; never auto-assigns)."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.scheduling import (
    CandidateComplianceResult,
    CandidateRetrievalEngine,
    CPSATScheduler,
    DeterministicComplianceEngine,
    GreedyScheduler,
    OptimizationPlan,
    SchedulingProblemInput,
    ShiftComplianceSummary,
    ShiftOptimizationOutcome,
    ShiftSchedulingContext,
    SkillRequirementSpec,
    SolverMode,
    SolverWeights,
    compute_credential_policy_hash,
    compute_scheduling_policy_fingerprint,
    resolve_shift_credential_specs,
)
from app.models.scheduling import SchedulingRecommendation, ShiftCredentialRequirement
from app.models.shift import Shift, ShiftAssignment
from app.repositories.scheduling_repository import SchedulingRepository
from app.repositories.shift_repository import ShiftRepository
from app.schemas.scheduling import (
    BatchOptimizeResponse,
    BatchShiftOutcomeRead,
    CandidateComplianceRead,
    ObjectiveBreakdownRead,
    RuleCheckRead,
    SchedulingRecommendationRead,
    ShiftCandidateAllocationRead,
    ShiftCandidatesResponse,
)
from app.services.errors import ConflictError, NotFoundError

BeforePersistHook = Callable[[list[UUID]], None]


class SchedulingService:
    """Orchestrates retrieval, compliance, optimization, and atomic proposal snapshots."""

    def __init__(self, session: Session, *, weights: SolverWeights | None = None) -> None:
        self._session = session
        self._retrieval = CandidateRetrievalEngine(session)
        self._compliance = DeterministicComplianceEngine()
        self._weights = weights or SolverWeights()
        self._repo = SchedulingRepository(session)
        self._shifts = ShiftRepository(session)

    def add_shift_credential_requirement(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        credential_type: str,
        is_mandatory: bool = True,
    ) -> ShiftCredentialRequirement:
        """Attach an explicit credential policy and invalidate outdated active proposals."""
        locked = self._repo.lock_shifts_for_update(agency_id=agency_id, shift_ids=[shift_id])
        if not locked:
            raise NotFoundError("Shift not found")
        row = self._repo.add_credential_requirement(
            agency_id=agency_id,
            shift_id=shift_id,
            credential_type=credential_type,
            is_mandatory=is_mandatory,
        )
        # Credential policy changed: immediately supersede prior active recommendations for shift
        self._repo.supersede_active_recommendations(agency_id=agency_id, shift_id=shift_id)
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError("Credential requirement already exists on this shift") from exc
        self._session.refresh(row)
        return row

    def inspect_shift_candidates(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        include_ineligible: bool = True,
    ) -> ShiftCandidatesResponse:
        """Retrieve candidates and run deterministic compliance with full per-rule evidence."""
        batch = self._retrieval.retrieve_for_shift(
            agency_id=agency_id,
            shift_id=shift_id,
            include_all_for_audit=include_ineligible,
        )
        summary = self._compliance.evaluate_shift(
            shift=batch.shift,
            candidates=batch.retrieved_candidates,
        )

        # Sort eligible candidates first (by soft marginal cost), then rejected/unknown.
        ordered_cands = sorted(
            summary.candidates,
            key=lambda c: (
                0 if c.eligible else 1,
                c.travel_km if c.travel_km is not None else 9999,
                -c.continuity_visits,
                c.synthetic_code,
            ),
        )
        if not include_ineligible:
            ordered_cands = [c for c in ordered_cands if c.eligible]

        return ShiftCandidatesResponse(
            shift_id=batch.shift.shift_id,
            external_ref=batch.shift.external_ref,
            remaining_slots=batch.shift.remaining_slots,
            total_agency_caregivers=batch.total_agency_caregivers,
            retrieved_count=len(batch.retrieved_candidates),
            eligible_count=summary.eligible_count,
            excluded_by_pre_filter=batch.excluded_by_pre_filter,
            rejected_by_rule=summary.rejected_by_rule,
            unknown_by_rule=summary.unknown_by_rule,
            uncovered_explanation=summary.uncovered_explanation,
            retrieval_ms=batch.retrieval_ms,
            candidates=[_candidate_to_schema(item) for item in ordered_cands],
        )

    def generate_shift_recommendation(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        actor_id: str,
        solver_mode: SolverMode = "ortools_cpsat",
        persist: bool = True,
        source_workflow_id: UUID | None = None,
        before_persist_hook: BeforePersistHook | None = None,
    ) -> SchedulingRecommendationRead:
        """Generate an explainable recommendation snapshot without creating ShiftAssignment rows."""
        if persist and source_workflow_id is not None:
            existing_rec = self._repo.get_by_source_workflow_id(
                agency_id=agency_id, source_workflow_id=source_workflow_id
            )
            if existing_rec is not None:
                return SchedulingRecommendationRead.model_validate(existing_rec)

        t0 = perf_counter()
        batch = self._retrieval.retrieve_for_shift(
            agency_id=agency_id,
            shift_id=shift_id,
            include_all_for_audit=False,
        )
        shift = batch.shift
        if shift.status in ("archived", "cancelled", "completed"):
            raise ConflictError(
                f"Cannot generate scheduling recommendation for shift in status '{shift.status}'"
            )
        if shift.remaining_slots <= 0:
            raise ConflictError("Shift already has full confirmed staffing coverage")

        summary = self._compliance.evaluate_shift(
            shift=shift,
            candidates=batch.retrieved_candidates,
        )
        problem = SchedulingProblemInput(
            shift=shift,
            snapshots_by_caregiver={c.caregiver_id: c for c in batch.retrieved_candidates},
            compliance=summary,
        )
        plan = _run_solver(solver_mode=solver_mode, problems=[problem], weights=self._weights)
        outcome = plan.shift_outcomes[shift.shift_id]
        total_runtime_ms = (perf_counter() - t0) * 1000.0
        cred_hash = compute_credential_policy_hash(shift.credential_requirements)
        policy_fp = _fingerprint_shift(shift)

        if not persist:
            return self._build_transient_recommendation(
                agency_id=agency_id,
                shift=shift,
                summary=summary,
                outcome=outcome,
                plan=plan,
                batch_run_id=None,
                cred_hash=cred_hash,
                policy_fingerprint=policy_fp,
                runtime_ms=total_runtime_ms,
                actor_id=actor_id,
            )

        if before_persist_hook is not None:
            before_persist_hook([shift.shift_id])

        # Close read snapshot so locked freshness verification observes committed concurrent writes.
        self._session.rollback()
        try:
            if source_workflow_id is not None:
                locked_existing = self._repo.get_by_source_workflow_id(
                    agency_id=agency_id, source_workflow_id=source_workflow_id
                )
                if locked_existing is not None:
                    self._session.rollback()
                    return SchedulingRecommendationRead.model_validate(locked_existing)
            self._verify_shifts_fresh_under_lock(
                agency_id=agency_id,
                shifts=[shift],
                expected_cred_hashes={shift.shift_id: cred_hash},
                expected_fingerprints={shift.shift_id: policy_fp},
            )
            row = self._persist_single_recommendation(
                agency_id=agency_id,
                shift=shift,
                summary=summary,
                outcome=outcome,
                plan=plan,
                batch_run_id=None,
                source_workflow_id=source_workflow_id,
                cred_hash=cred_hash,
                policy_fingerprint=policy_fp,
                runtime_ms=total_runtime_ms,
                actor_id=actor_id,
            )
            self._session.commit()
            self._session.refresh(row)
        except Exception:
            self._session.rollback()
            raise

        return SchedulingRecommendationRead.model_validate(row)

    def optimize_batch(
        self,
        *,
        agency_id: UUID,
        actor_id: str,
        shift_ids: list[UUID] | None = None,
        solver_mode: SolverMode = "ortools_cpsat",
        persist: bool = True,
        before_persist_hook: BeforePersistHook | None = None,
    ) -> BatchOptimizeResponse:
        """Jointly optimize uncovered agency shifts sharing caregivers, travel, and weekly hours."""
        target_ids = (
            list(dict.fromkeys(shift_ids))
            if shift_ids is not None
            else self._repo.list_open_shift_ids(agency_id=agency_id)
        )
        batch_run_id = uuid4()
        if not target_ids:
            empty_plan = _run_solver(solver_mode=solver_mode, problems=[], weights=self._weights)
            return BatchOptimizeResponse(
                batch_run_id=batch_run_id,
                solver_mode=empty_plan.solver_mode,
                solver_termination_status=empty_plan.solver_termination_status,
                coverage_outcome=empty_plan.coverage_outcome,
                solver_status=empty_plan.solver_status,
                runtime_ms=empty_plan.runtime_ms,
                total_required_slots=0,
                total_filled_slots=0,
                pass1_termination_status=empty_plan.pass1_termination_status,
                pass2_termination_status=empty_plan.pass2_termination_status,
                objective_breakdown=ObjectiveBreakdownRead(
                    **asdict(empty_plan.objective_breakdown)
                ),
                shifts=[],
            )

        retrieved_map = self._retrieval.retrieve_for_shifts(
            agency_id=agency_id,
            shift_ids=target_ids,
            include_all_for_audit=False,
        )
        problems: list[SchedulingProblemInput] = []
        summaries: dict[UUID, ShiftComplianceSummary] = {}
        cred_hashes: dict[UUID, str] = {}
        policy_fps: dict[UUID, str] = {}

        for sid in target_ids:
            batch = retrieved_map[sid]
            if batch.shift.status in ("archived", "cancelled", "completed"):
                raise ConflictError(
                    f"Shift {batch.shift.external_ref} cannot be optimized in status "
                    f"'{batch.shift.status}'"
                )
            if batch.shift.remaining_slots <= 0:
                continue
            summary = self._compliance.evaluate_shift(
                shift=batch.shift,
                candidates=batch.retrieved_candidates,
                batch_mode=len(target_ids) > 1,
            )
            summaries[sid] = summary
            cred_hashes[sid] = compute_credential_policy_hash(batch.shift.credential_requirements)
            policy_fps[sid] = _fingerprint_shift(batch.shift)
            problems.append(
                SchedulingProblemInput(
                    shift=batch.shift,
                    snapshots_by_caregiver={c.caregiver_id: c for c in batch.retrieved_candidates},
                    compliance=summary,
                )
            )

        plan = _run_solver(solver_mode=solver_mode, problems=problems, weights=self._weights)

        persisted_rows: dict[UUID, SchedulingRecommendation] = {}
        if persist and problems:
            if before_persist_hook is not None:
                before_persist_hook([p.shift.shift_id for p in problems])

            self._session.rollback()
            try:
                self._verify_shifts_fresh_under_lock(
                    agency_id=agency_id,
                    shifts=[p.shift for p in problems],
                    expected_cred_hashes=cred_hashes,
                    expected_fingerprints=policy_fps,
                )
                for prob in problems:
                    sid = prob.shift.shift_id
                    persisted_rows[sid] = self._persist_single_recommendation(
                        agency_id=agency_id,
                        shift=prob.shift,
                        summary=summaries[sid],
                        outcome=plan.shift_outcomes[sid],
                        plan=plan,
                        batch_run_id=batch_run_id,
                        cred_hash=cred_hashes[sid],
                        policy_fingerprint=policy_fps[sid],
                        runtime_ms=plan.runtime_ms,
                        actor_id=actor_id,
                    )
                self._session.commit()
                for row in persisted_rows.values():
                    self._session.refresh(row)
            except Exception:
                self._session.rollback()
                raise

        shift_reads: list[BatchShiftOutcomeRead] = []
        for prob in problems:
            sid = prob.shift.shift_id
            outcome = plan.shift_outcomes[sid]
            persisted_row = persisted_rows.get(sid)
            shift_reads.append(
                BatchShiftOutcomeRead(
                    recommendation_id=persisted_row.id if persisted_row is not None else None,
                    shift_id=outcome.shift_id,
                    external_ref=outcome.external_ref,
                    urgency=outcome.urgency,
                    required_slots=outcome.required_slots,
                    filled_slots=outcome.filled_slots,
                    uncovered_slots=outcome.uncovered_slots,
                    status=outcome.status,
                    selected_allocations=[
                        ShiftCandidateAllocationRead(**asdict(a))
                        for a in outcome.selected_allocations
                    ],
                    ranked_alternatives=[
                        ShiftCandidateAllocationRead(**asdict(a))
                        for a in outcome.ranked_alternatives
                    ],
                    uncovered_explanation=outcome.uncovered_explanation,
                    rejected_by_rule=outcome.rejected_by_rule,
                    unknown_by_rule=outcome.unknown_by_rule,
                )
            )

        return BatchOptimizeResponse(
            batch_run_id=batch_run_id,
            solver_mode=plan.solver_mode,
            solver_termination_status=plan.solver_termination_status,
            coverage_outcome=plan.coverage_outcome,
            solver_status=plan.solver_status,
            runtime_ms=plan.runtime_ms,
            total_required_slots=plan.total_required_slots,
            total_filled_slots=plan.total_filled_slots,
            pass1_termination_status=plan.pass1_termination_status,
            pass2_termination_status=plan.pass2_termination_status,
            objective_breakdown=ObjectiveBreakdownRead(**asdict(plan.objective_breakdown)),
            shifts=shift_reads,
        )

    def list_shift_recommendations(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[SchedulingRecommendation], int]:
        """List persisted recommendation snapshots for an agency-scoped shift."""
        shift = self._shifts.get_by_id(agency_id=agency_id, shift_id=shift_id)
        if shift is None:
            raise NotFoundError("Shift not found")
        return self._repo.list_recommendations_for_shift(
            agency_id=agency_id, shift_id=shift_id, limit=limit, offset=offset
        )

    def _verify_shifts_fresh_under_lock(
        self,
        *,
        agency_id: UUID,
        shifts: list[ShiftSchedulingContext],
        expected_cred_hashes: dict[UUID, str],
        expected_fingerprints: dict[UUID, str],
    ) -> None:
        """Lock Agency (`FOR SHARE`) then Shifts (`FOR UPDATE`) and reject stale state/policies."""
        agency = self._repo.lock_agency_for_share(agency_id=agency_id)
        if agency is None:
            raise NotFoundError("Agency not found")

        shift_ids = [s.shift_id for s in shifts]
        locked_rows = self._repo.lock_shifts_for_update(agency_id=agency_id, shift_ids=shift_ids)
        locked_by_id: dict[UUID, Shift] = {row.id: row for row in locked_rows}

        for shift in shifts:
            live_shift = locked_by_id.get(shift.shift_id)
            if live_shift is None:
                raise NotFoundError(f"Shift {shift.shift_id} not found")
            if live_shift.status in ("archived", "cancelled", "completed"):
                raise ConflictError(
                    f"Shift {shift.external_ref} transitioned to '{live_shift.status}' concurrently"
                )
            if live_shift.version != shift.shift_version:
                raise ConflictError(
                    f"Shift {shift.external_ref} was modified concurrently "
                    f"(expected version {shift.shift_version}, live {live_shift.version})"
                )

            live_confirmed = int(
                self._session.scalar(
                    select(func.count())
                    .select_from(ShiftAssignment)
                    .where(
                        ShiftAssignment.agency_id == agency_id,
                        ShiftAssignment.shift_id == shift.shift_id,
                        ShiftAssignment.status == "confirmed",
                    )
                )
                or 0
            )
            if live_confirmed != shift.confirmed_staff_count:
                raise ConflictError(
                    f"Confirmed assignments on shift {shift.external_ref} changed concurrently"
                )

            live_creds = self._repo.list_credential_requirements(
                agency_id=agency_id, shift_id=shift.shift_id
            )
            live_cred_specs = resolve_shift_credential_specs(
                agency_settings=agency.settings_json,
                explicit_requirements=[(cr.credential_type, cr.is_mandatory) for cr in live_creds],
            )
            live_cred_hash = compute_credential_policy_hash(live_cred_specs)
            if live_cred_hash != expected_cred_hashes[shift.shift_id]:
                raise ConflictError(
                    f"Credential policy on shift {shift.external_ref} changed concurrently; "
                    "re-run recommendation generation"
                )

            live_skill_rows = self._repo.list_skill_requirements(
                agency_id=agency_id, shift_id=shift.shift_id
            )
            live_skill_specs = [
                SkillRequirementSpec(
                    skill_id=sr.skill_id,
                    skill_code="",
                    skill_name="",
                    minimum_proficiency=sr.minimum_proficiency,
                    is_mandatory=sr.is_mandatory,
                )
                for sr in live_skill_rows
            ]
            live_fp = compute_scheduling_policy_fingerprint(
                agency_timezone=agency.timezone,
                agency_settings=agency.settings_json,
                credential_requirements=live_cred_specs,
                skill_requirements=live_skill_specs,
            )
            if live_fp != expected_fingerprints[shift.shift_id]:
                raise ConflictError(
                    f"Scheduling policy on agency or shift {shift.external_ref} changed "
                    "concurrently; re-run recommendation generation"
                )

    def _build_payloads(
        self,
        *,
        summary: ShiftComplianceSummary,
        outcome: ShiftOptimizationOutcome,
        plan: OptimizationPlan,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str | None, str]:
        evidence_by_cg = {
            str(cand.caregiver_id): [
                {
                    "rule_code": chk.rule_code,
                    "outcome": chk.outcome,
                    "evidence_ref": chk.evidence_ref,
                    "message": chk.message,
                }
                for chk in cand.rule_checks
            ]
            for cand in summary.candidates
        }

        recommendations_json: dict[str, Any] = {
            "selected": [
                {
                    **_serialize_alloc(alloc),
                    "compliance_evidence": evidence_by_cg.get(str(alloc.caregiver_id), []),
                }
                for alloc in outcome.selected_allocations
            ],
            "alternatives": [
                {
                    **_serialize_alloc(alloc),
                    "compliance_evidence": evidence_by_cg.get(str(alloc.caregiver_id), []),
                }
                for alloc in outcome.ranked_alternatives
            ],
        }
        compliance_summary_json: dict[str, Any] = {
            "evaluated_count": summary.evaluated_count,
            "eligible_count": summary.eligible_count,
            "rejected_by_rule": outcome.rejected_by_rule,
            "unknown_by_rule": outcome.unknown_by_rule,
            "uncovered_explanation": outcome.uncovered_explanation,
        }
        objective_json = asdict(plan.objective_breakdown)
        explanation_summary = _compose_explanation_summary(outcome=outcome, plan=plan)

        # Never report UNKNOWN or MODEL_INVALID solver outcomes as proven infeasibility.
        if plan.solver_termination_status in ("UNKNOWN", "MODEL_INVALID"):
            infeasibility_reason = None
        elif outcome.status in ("infeasible", "partial"):
            infeasibility_reason = outcome.uncovered_explanation
        else:
            infeasibility_reason = None

        return (
            recommendations_json,
            compliance_summary_json,
            objective_json,
            infeasibility_reason,
            explanation_summary,
        )

    def _build_transient_recommendation(
        self,
        *,
        agency_id: UUID,
        shift: ShiftSchedulingContext,
        summary: ShiftComplianceSummary,
        outcome: ShiftOptimizationOutcome,
        plan: OptimizationPlan,
        batch_run_id: UUID | None,
        cred_hash: str,
        policy_fingerprint: str,
        runtime_ms: float,
        actor_id: str,
    ) -> SchedulingRecommendationRead:
        (
            recommendations_json,
            compliance_summary_json,
            objective_json,
            infeasibility_reason,
            explanation_summary,
        ) = self._build_payloads(summary=summary, outcome=outcome, plan=plan)
        return SchedulingRecommendationRead(
            id=None,
            agency_id=agency_id,
            shift_id=shift.shift_id,
            batch_run_id=batch_run_id,
            solver_mode=plan.solver_mode,
            solver_termination_status=plan.solver_termination_status,
            coverage_outcome=plan.coverage_outcome,
            status=outcome.status,
            shift_version_snapshot=shift.shift_version,
            credential_policy_hash=cred_hash,
            scheduling_policy_fingerprint=policy_fingerprint,
            required_slots=outcome.required_slots,
            filled_slots=outcome.filled_slots,
            objective_value=plan.objective_breakdown.total_objective,
            objective_breakdown_json=objective_json,
            compliance_summary_json=compliance_summary_json,
            recommendations_json=recommendations_json,
            infeasibility_reason=infeasibility_reason,
            explanation_summary=explanation_summary,
            runtime_ms=runtime_ms,
            created_by_actor=actor_id,
            created_at=datetime.now(UTC),
        )

    def _persist_single_recommendation(
        self,
        *,
        agency_id: UUID,
        shift: ShiftSchedulingContext,
        summary: ShiftComplianceSummary,
        outcome: ShiftOptimizationOutcome,
        plan: OptimizationPlan,
        batch_run_id: UUID | None,
        cred_hash: str,
        policy_fingerprint: str,
        runtime_ms: float,
        actor_id: str,
        source_workflow_id: UUID | None = None,
    ) -> SchedulingRecommendation:
        (
            recommendations_json,
            compliance_summary_json,
            objective_json,
            infeasibility_reason,
            explanation_summary,
        ) = self._build_payloads(summary=summary, outcome=outcome, plan=plan)

        self._repo.supersede_active_recommendations(agency_id=agency_id, shift_id=shift.shift_id)
        try:
            return self._repo.create_recommendation(
                agency_id=agency_id,
                shift_id=shift.shift_id,
                batch_run_id=batch_run_id,
                source_workflow_id=source_workflow_id,
                solver_mode=plan.solver_mode,
                solver_termination_status=plan.solver_termination_status,
                coverage_outcome=plan.coverage_outcome,
                status=outcome.status,
                shift_version_snapshot=shift.shift_version,
                credential_policy_hash=cred_hash,
                scheduling_policy_fingerprint=policy_fingerprint,
                required_slots=outcome.required_slots,
                filled_slots=outcome.filled_slots,
                objective_value=plan.objective_breakdown.total_objective,
                objective_breakdown_json=objective_json,
                compliance_summary_json=compliance_summary_json,
                recommendations_json=recommendations_json,
                infeasibility_reason=infeasibility_reason,
                explanation_summary=explanation_summary,
                runtime_ms=runtime_ms,
                created_by_actor=actor_id,
            )
        except IntegrityError as exc:
            raise ConflictError(
                f"Concurrent active recommendation conflict for shift {shift.external_ref}"
            ) from exc


def _fingerprint_shift(shift: ShiftSchedulingContext) -> str:
    return compute_scheduling_policy_fingerprint(
        agency_timezone=shift.agency_timezone,
        agency_settings=shift.agency_settings,
        credential_requirements=shift.credential_requirements,
        skill_requirements=shift.skill_requirements,
    )


def _run_solver(
    *,
    solver_mode: SolverMode,
    problems: list[SchedulingProblemInput],
    weights: SolverWeights,
) -> OptimizationPlan:
    if solver_mode == "greedy_baseline":
        return GreedyScheduler(weights=weights).solve(problems)
    return CPSATScheduler(weights=weights).solve(problems)


def _candidate_to_schema(cand: CandidateComplianceResult) -> CandidateComplianceRead:
    return CandidateComplianceRead(
        caregiver_id=cand.caregiver_id,
        synthetic_code=cand.synthetic_code,
        display_name=cand.display_name,
        home_region=cand.home_region,
        eligible=cand.eligible,
        rule_checks=[
            RuleCheckRead(
                rule_code=chk.rule_code,
                outcome=chk.outcome,
                evidence_ref=chk.evidence_ref,
                message=chk.message,
                details=chk.details,
            )
            for chk in cand.rule_checks
        ],
        rejection_reasons=cand.rejection_reasons,
        unknown_reasons=cand.unknown_reasons,
        travel_km=cand.travel_km,
        travel_minutes=cand.travel_minutes,
        existing_week_minutes=cand.existing_week_minutes,
        projected_week_minutes=cand.projected_week_minutes,
        max_weekly_minutes=cand.max_weekly_minutes,
        soft_overtime_minutes=cand.soft_overtime_minutes,
        preference_score=cand.preference_score,
        continuity_visits=cand.continuity_visits,
        skill_bonus=cand.skill_bonus,
        weekly_slices=cand.weekly_slices,
    )


def _serialize_alloc(alloc: Any) -> dict[str, Any]:
    raw = asdict(alloc)
    raw["caregiver_id"] = str(alloc.caregiver_id)
    return raw


def _compose_explanation_summary(
    *,
    outcome: ShiftOptimizationOutcome,
    plan: OptimizationPlan,
) -> str:
    if plan.solver_termination_status in ("UNKNOWN", "MODEL_INVALID"):
        return outcome.uncovered_explanation or (
            f"[{plan.solver_mode}] Solver ended with {plan.solver_termination_status} for "
            f"{outcome.external_ref}; allocation undetermined."
        )
    if outcome.status == "infeasible":
        return outcome.uncovered_explanation or (
            f"Shift {outcome.external_ref} infeasible under hard compliance constraints."
        )
    if outcome.filled_slots == 0:
        return outcome.uncovered_explanation or (
            f"[{plan.solver_mode}] Shift {outcome.external_ref} left uncovered under joint "
            "capacity/travel constraints."
        )
    selected_names = ", ".join(
        f"{item.synthetic_code} ({item.travel_km} km, {item.continuity_visits} prior visits)"
        for item in outcome.selected_allocations
    )
    prefix = (
        f"[{plan.solver_mode} / {plan.solver_termination_status}] Proposed "
        f"{outcome.filled_slots}/{outcome.required_slots} caregiver(s) for "
        f"{outcome.external_ref} pending coordinator approval: {selected_names}."
    )
    if outcome.uncovered_explanation:
        return f"{prefix} {outcome.uncovered_explanation}"
    return prefix
