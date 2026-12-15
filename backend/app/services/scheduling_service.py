"""Explainable Scheduling Recommendation Service (proposes only; never auto-assigns)."""

from dataclasses import asdict
from datetime import UTC, datetime
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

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
    SolverMode,
    SolverWeights,
)
from app.models.scheduling import SchedulingRecommendation, ShiftCredentialRequirement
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


class SchedulingService:
    """Orchestrates retrieval, compliance, optimization, and proposal snapshots."""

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
        """Attach an explicit credential requirement to an agency-scoped shift."""
        shift = self._shifts.get_by_id(agency_id=agency_id, shift_id=shift_id)
        if shift is None:
            raise NotFoundError("Shift not found")
        row = self._repo.add_credential_requirement(
            agency_id=agency_id,
            shift_id=shift_id,
            credential_type=credential_type,
            is_mandatory=is_mandatory,
        )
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
    ) -> SchedulingRecommendationRead:
        """Generate an explainable recommendation snapshot without creating ShiftAssignment rows."""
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

        return self._build_or_persist_recommendation(
            agency_id=agency_id,
            shift=shift,
            summary=summary,
            outcome=outcome,
            plan=plan,
            batch_run_id=None,
            runtime_ms=total_runtime_ms,
            actor_id=actor_id,
            persist=persist,
        )

    def optimize_batch(
        self,
        *,
        agency_id: UUID,
        actor_id: str,
        shift_ids: list[UUID] | None = None,
        solver_mode: SolverMode = "ortools_cpsat",
        persist: bool = True,
    ) -> BatchOptimizeResponse:
        """Jointly optimize uncovered agency shifts sharing caregivers and hour budgets."""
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
                solver_mode=solver_mode,
                solver_status=empty_plan.solver_status,
                runtime_ms=empty_plan.runtime_ms,
                total_required_slots=0,
                total_filled_slots=0,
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
            )
            summaries[sid] = summary
            problems.append(
                SchedulingProblemInput(
                    shift=batch.shift,
                    snapshots_by_caregiver={c.caregiver_id: c for c in batch.retrieved_candidates},
                    compliance=summary,
                )
            )

        plan = _run_solver(solver_mode=solver_mode, problems=problems, weights=self._weights)

        shift_reads: list[BatchShiftOutcomeRead] = []
        for prob in problems:
            sid = prob.shift.shift_id
            outcome = plan.shift_outcomes[sid]
            persisted_id: UUID | None = None
            if persist:
                rec = self._build_or_persist_recommendation(
                    agency_id=agency_id,
                    shift=prob.shift,
                    summary=summaries[sid],
                    outcome=outcome,
                    plan=plan,
                    batch_run_id=batch_run_id,
                    runtime_ms=plan.runtime_ms,
                    actor_id=actor_id,
                    persist=True,
                    commit=False,
                )
                persisted_id = rec.id
            shift_reads.append(
                BatchShiftOutcomeRead(
                    recommendation_id=persisted_id,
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

        if persist and problems:
            self._session.commit()

        return BatchOptimizeResponse(
            batch_run_id=batch_run_id,
            solver_mode=plan.solver_mode,
            solver_status=plan.solver_status,
            runtime_ms=plan.runtime_ms,
            total_required_slots=plan.total_required_slots,
            total_filled_slots=plan.total_filled_slots,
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

    def _build_or_persist_recommendation(
        self,
        *,
        agency_id: UUID,
        shift: Any,
        summary: ShiftComplianceSummary,
        outcome: ShiftOptimizationOutcome,
        plan: OptimizationPlan,
        batch_run_id: UUID | None,
        runtime_ms: float,
        actor_id: str,
        persist: bool,
        commit: bool = True,
    ) -> SchedulingRecommendationRead:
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
        infeasibility_reason = (
            outcome.uncovered_explanation if outcome.status in ("infeasible", "partial") else None
        )

        if not persist:
            return SchedulingRecommendationRead(
                id=None,
                agency_id=agency_id,
                shift_id=shift.shift_id,
                batch_run_id=batch_run_id,
                solver_mode=plan.solver_mode,
                status=outcome.status,
                shift_version_snapshot=shift.shift_version,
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

        self._repo.supersede_active_recommendations(agency_id=agency_id, shift_id=shift.shift_id)
        row = self._repo.create_recommendation(
            agency_id=agency_id,
            shift_id=shift.shift_id,
            batch_run_id=batch_run_id,
            solver_mode=plan.solver_mode,
            status=outcome.status,
            shift_version_snapshot=shift.shift_version,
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
        if commit:
            self._session.commit()
            self._session.refresh(row)
        return SchedulingRecommendationRead.model_validate(row)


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
    if outcome.status == "infeasible":
        return outcome.uncovered_explanation or (
            f"Shift {outcome.external_ref} infeasible under hard compliance constraints."
        )
    selected_names = ", ".join(
        f"{item.synthetic_code} ({item.travel_km} km, {item.continuity_visits} prior visits)"
        for item in outcome.selected_allocations
    )
    prefix = (
        f"[{plan.solver_mode}] Proposed {outcome.filled_slots}/{outcome.required_slots} "
        f"caregiver(s) for {outcome.external_ref} pending coordinator approval: {selected_names}."
    )
    if outcome.uncovered_explanation:
        return f"{prefix} {outcome.uncovered_explanation}"
    return prefix
