"""Google OR-Tools CP-SAT two-pass lexicographic optimizer & consecutive-arc travel model."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from time import perf_counter
from typing import Literal
from uuid import UUID

from ortools.sat.python import cp_model

from app.domain.scheduling.compliance import _resolve_soft_overtime_threshold
from app.domain.scheduling.travel import (
    ScheduleNode,
    collect_caregiver_fixed_nodes,
    evaluate_sequential_transfer,
    shift_to_optional_node,
)
from app.domain.scheduling.types import (
    CandidateComplianceResult,
    CaregiverCandidateSnapshot,
    CoverageOutcome,
    ShiftComplianceSummary,
    ShiftSchedulingContext,
    SolverMode,
    SolverTerminationStatus,
)
from app.domain.scheduling.week_time import (
    compute_existing_minutes_by_week,
    split_interval_by_agency_weeks,
)

PlanStatus = Literal[
    "optimal",
    "feasible",
    "partial",
    "uncovered",
    "infeasible",
    "unknown",
    "model_invalid",
]

_URGENCY_MULTIPLIER: dict[str, int] = {
    "low": 1,
    "medium": 2,
    "high": 4,
    "critical": 8,
}

_ORTOOLS_STATUS_MAP: dict[int, SolverTerminationStatus] = {
    int(cp_model.OPTIMAL): "OPTIMAL",
    int(cp_model.FEASIBLE): "FEASIBLE",
    int(cp_model.INFEASIBLE): "INFEASIBLE",
    int(cp_model.UNKNOWN): "UNKNOWN",
    int(cp_model.MODEL_INVALID): "MODEL_INVALID",
}


@dataclass(frozen=True)
class SolverWeights:
    """Integer objective weights and solver execution bounds."""

    uncovered_weight: int = 1_000_000
    travel_weight: int = 100
    overtime_weight: int = 10
    fairness_weight: int = 2
    preference_weight: int = 15
    continuity_weight: int = 500
    skill_weight: int = 100
    max_time_seconds: float = 5.0


@dataclass(frozen=True)
class ObjectiveBreakdown:
    """Decomposed integer objective components for explainability and evaluation."""

    total_objective: int
    uncovered_cost: int
    travel_cost: int
    overtime_cost: int
    fairness_cost: int
    preference_bonus: int
    continuity_bonus: int
    skill_bonus: int
    max_utilization_bp: int


@dataclass(frozen=True)
class ShiftCandidateAllocation:
    """Single selected or alternative caregiver evaluation with trade-off notes."""

    caregiver_id: UUID
    synthetic_code: str
    display_name: str
    home_region: str
    selected: bool
    marginal_cost: int
    travel_km: int
    travel_minutes: int
    existing_week_minutes: int
    projected_week_minutes: int
    max_weekly_minutes: int
    soft_overtime_minutes: int
    preference_score: int
    continuity_visits: int
    skill_bonus: int
    trade_off_summary: str


@dataclass(frozen=True)
class ShiftOptimizationOutcome:
    """Per-shift assignment selection, alternatives, and uncovered diagnosis."""

    shift_id: UUID
    external_ref: str
    urgency: str
    required_slots: int
    filled_slots: int
    uncovered_slots: int
    status: Literal["proposed", "partial", "uncovered", "infeasible"]
    selected_allocations: list[ShiftCandidateAllocation]
    ranked_alternatives: list[ShiftCandidateAllocation]
    uncovered_explanation: str | None
    rejected_by_rule: dict[str, int]
    unknown_by_rule: dict[str, int]


@dataclass(frozen=True)
class OptimizationPlan:
    """Complete solver output with separated termination statuses & coverage outcome."""

    solver_mode: SolverMode
    solver_termination_status: SolverTerminationStatus
    coverage_outcome: CoverageOutcome
    solver_status: PlanStatus
    runtime_ms: float
    total_required_slots: int
    total_filled_slots: int
    objective_breakdown: ObjectiveBreakdown
    shift_outcomes: dict[UUID, ShiftOptimizationOutcome] = field(default_factory=dict)
    pass1_termination_status: SolverTerminationStatus | None = None
    pass2_termination_status: SolverTerminationStatus | None = None


@dataclass(frozen=True)
class SchedulingProblemInput:
    """Paired shift context, snapshots, and deterministic compliance evaluation."""

    shift: ShiftSchedulingContext
    snapshots_by_caregiver: dict[UUID, CaregiverCandidateSnapshot]
    compliance: ShiftComplianceSummary


SolverHook = Callable[[cp_model.CpModel, float], tuple[int, cp_model.CpSolver | None]]


def _default_cp_solve(
    model: cp_model.CpModel, max_time_seconds: float
) -> tuple[int, cp_model.CpSolver]:
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max_time_seconds
    solver.parameters.num_search_workers = 1
    status = int(solver.solve(model))
    return status, solver


class CPSATScheduler:
    """Two-pass lexicographic OR-Tools CP-SAT optimizer with consecutive-arc travel."""

    def __init__(
        self,
        weights: SolverWeights | None = None,
        *,
        solve_fn: SolverHook | None = None,
        pass2_solve_fn: SolverHook | None = None,
    ) -> None:
        self._weights = weights or SolverWeights()
        self._solve_fn = solve_fn or _default_cp_solve
        self._pass2_solve_fn = pass2_solve_fn or self._solve_fn

    def solve(self, problems: list[SchedulingProblemInput]) -> OptimizationPlan:
        """Execute Pass 1 (coverage maximization) then Pass 2 (soft cost minimization)."""
        t0 = perf_counter()
        if not problems:
            return OptimizationPlan(
                solver_mode="ortools_cpsat",
                solver_termination_status="OPTIMAL",
                coverage_outcome="full",
                solver_status="optimal",
                runtime_ms=0.0,
                total_required_slots=0,
                total_filled_slots=0,
                objective_breakdown=ObjectiveBreakdown(0, 0, 0, 0, 0, 0, 0, 0, 0),
                shift_outcomes={},
                pass1_termination_status="OPTIMAL",
                pass2_termination_status="OPTIMAL",
            )

        w = self._weights
        if w.max_time_seconds <= 0:
            runtime_ms = (perf_counter() - t0) * 1000.0
            return _build_non_incumbent_plan(
                solver_mode="ortools_cpsat",
                termination_status="MODEL_INVALID",
                problems=problems,
                runtime_ms=runtime_ms,
                weights=w,
                diagnostic="Solver max_time_seconds must be positive (MODEL_INVALID).",
                pass1_status="MODEL_INVALID",
                pass2_status=None,
            )

        model = cp_model.CpModel()
        x_vars: dict[tuple[UUID, UUID], cp_model.IntVar] = {}
        u_vars: dict[UUID, cp_model.IntVar] = {}
        comp_lookup: dict[tuple[UUID, UUID], CandidateComplianceResult] = {}

        # (cg_id, week_key) -> (existing, max_wk, soft_thresh, [(shift_id, slice_mins)])
        cg_week_entries: dict[
            tuple[UUID, str],
            tuple[int, int, int, list[tuple[UUID, int]]],
        ] = {}
        cg_candidate_shifts: dict[UUID, list[tuple[ShiftSchedulingContext, cp_model.IntVar]]] = (
            defaultdict(list)
        )

        for s_idx, prob in enumerate(problems):
            shift = prob.shift
            if shift.remaining_slots < 0 or shift.end_at <= shift.start_at:
                runtime_ms = (perf_counter() - t0) * 1000.0
                return _build_non_incumbent_plan(
                    solver_mode="ortools_cpsat",
                    termination_status="MODEL_INVALID",
                    problems=problems,
                    runtime_ms=runtime_ms,
                    weights=w,
                    diagnostic=(f"Invalid shift bounds for {shift.external_ref} (MODEL_INVALID)."),
                    pass1_status="MODEL_INVALID",
                    pass2_status=None,
                )

            eligible = [c for c in prob.compliance.candidates if c.eligible]

            u_var = model.new_int_var(0, shift.remaining_slots, f"uncovered_{s_idx}")
            u_vars[shift.shift_id] = u_var

            shift_slices = split_interval_by_agency_weeks(
                start_at=shift.start_at,
                end_at=shift.end_at,
                agency_timezone=shift.agency_timezone,
            )

            shift_vars: list[cp_model.IntVar] = []
            for g_idx, cand in enumerate(eligible):
                var = model.new_bool_var(f"x_{s_idx}_{g_idx}")
                x_vars[(shift.shift_id, cand.caregiver_id)] = var
                comp_lookup[(shift.shift_id, cand.caregiver_id)] = cand
                shift_vars.append(var)
                cg_candidate_shifts[cand.caregiver_id].append((shift, var))

                snap = prob.snapshots_by_caregiver[cand.caregiver_id]
                soft_thresh = _resolve_soft_overtime_threshold(shift, snap)
                existing_by_week = compute_existing_minutes_by_week(
                    spans=[(sp.start_at, sp.end_at, sp.status) for sp in snap.existing_assignments],
                    agency_timezone=shift.agency_timezone,
                )
                for sl in shift_slices:
                    key = (cand.caregiver_id, sl.week_key)
                    if key not in cg_week_entries:
                        cg_week_entries[key] = (
                            existing_by_week.get(sl.week_key, 0),
                            cand.max_weekly_minutes,
                            soft_thresh,
                            [],
                        )
                    cg_week_entries[key][3].append((shift.shift_id, sl.minutes))

            # Hard constraint 1: Demand & uncovered slack balance
            model.add(sum(shift_vars) + u_var == shift.remaining_slots)

        # Hard constraint 2: Combined existing (fixed) + proposed (optional) consecutive travel.
        # Unrelated pre-existing fixed->fixed historical edges are skipped to avoid false global
        # infeasibility; every arc adjacent to at least one optional shift enforces:
        #   - If a fixed assignment lies strictly between n1 and n2, the arc is always broken.
        #   - Otherwise: p_1 + p_2 - sum(opt_intervening) <= 1 (fixed presence p = 1, opt = var).
        for cg_id, cg_entries in cg_candidate_shifts.items():
            snaps_for_cg = [
                prob.snapshots_by_caregiver[cg_id]
                for prob in problems
                if cg_id in prob.snapshots_by_caregiver
            ]
            fixed_nodes = collect_caregiver_fixed_nodes(
                snapshots=snaps_for_cg,
                default_agency_settings=cg_entries[0][0].agency_settings,
            )
            combined: list[tuple[ScheduleNode, cp_model.IntVar | None]] = [
                *((fn, None) for fn in fixed_nodes),
                *((shift_to_optional_node(sh), var) for sh, var in cg_entries),
            ]
            combined.sort(
                key=lambda item: (
                    item[0].start_at,
                    item[0].end_at,
                    0 if item[0].is_fixed else 1,
                    item[0].node_id,
                )
            )
            k = len(combined)
            for i in range(k):
                n1, v1 = combined[i]
                for j in range(i + 1, k):
                    n2, v2 = combined[j]
                    if n1.is_fixed and n2.is_fixed:
                        continue
                    if n1.end_at > n2.start_at and n1.start_at < n2.end_at:
                        if v1 is not None and v2 is not None:
                            model.add(v1 + v2 <= 1)
                        elif v1 is not None:
                            model.add(v1 == 0)
                        elif v2 is not None:
                            model.add(v2 == 0)
                        continue

                    settings = n2.agency_settings or n1.agency_settings
                    transfer = evaluate_sequential_transfer(
                        first_end_at=n1.end_at,
                        first_region=n1.service_region,
                        second_start_at=n2.start_at,
                        second_region=n2.service_region,
                        agency_settings=settings,
                        first_client_id=n1.client_id,
                        second_client_id=n2.client_id,
                    )
                    if transfer.feasible:
                        continue

                    between = [
                        (nm, vm)
                        for idx_m, (nm, vm) in enumerate(combined)
                        if idx_m not in (i, j)
                        and n1.end_at <= nm.start_at
                        and nm.end_at <= n2.start_at
                    ]
                    if any(nm.is_fixed for nm, _vm in between):
                        # Fixed existing node always intervenes between n1 and n2 cleanly
                        continue

                    opt_intervening = [vm for _nm, vm in between if vm is not None]
                    if v1 is not None and v2 is not None:
                        if opt_intervening:
                            model.add(v1 + v2 - sum(opt_intervening) <= 1)
                        else:
                            model.add(v1 + v2 <= 1)
                    elif v1 is None and v2 is not None:
                        # Fixed prior n1 -> Optional n2: v2 <= sum(opt_intervening)
                        model.add(v2 <= sum(opt_intervening) if opt_intervening else v2 == 0)
                    elif v1 is not None and v2 is None:
                        # Optional n1 -> Fixed next n2: v1 <= sum(opt_intervening)
                        model.add(v1 <= sum(opt_intervening) if opt_intervening else v1 == 0)

        # Hard constraint 3: Split-week working-hour limits + Soft overtime & Fairness
        overtime_vars: list[cp_model.IntVar] = []
        max_util_bp = model.new_int_var(0, 10_000, "max_utilization_bp")

        for wk_idx, ((cg_id, _week_key), entry) in enumerate(sorted(cg_week_entries.items())):
            existing_mins, max_weekly_mins, soft_threshold, contribs = entry
            added_terms = [slice_mins * x_vars[(sid, cg_id)] for sid, slice_mins in contribs]
            total_mins = existing_mins + sum(added_terms)
            model.add(total_mins <= max_weekly_mins)

            ot_var = model.new_int_var(0, max(0, max_weekly_mins), f"ot_{wk_idx}")
            model.add(ot_var >= total_mins - soft_threshold)
            overtime_vars.append(ot_var)

            if max_weekly_mins > 0:
                model.add(max_util_bp * max_weekly_mins >= 10_000 * total_mins)

        # Pass 1 objective: strictly maximize urgency-weighted covered slots (minimize uncovered)
        uncovered_weighted_expr = sum(
            _URGENCY_MULTIPLIER.get(prob.shift.urgency, 2) * u_vars[prob.shift.shift_id]
            for prob in problems
        )
        model.minimize(uncovered_weighted_expr)

        raw_status_1, solver_1 = self._solve_fn(model, w.max_time_seconds)
        term_1 = _ORTOOLS_STATUS_MAP.get(raw_status_1, "UNKNOWN")
        if term_1 not in ("OPTIMAL", "FEASIBLE") or solver_1 is None:
            runtime_ms = (perf_counter() - t0) * 1000.0
            diag = (
                "Solver terminated with proven INFEASIBLE status in coverage pass."
                if term_1 == "INFEASIBLE"
                else (
                    f"Solver terminated with status {term_1} before producing a feasible "
                    "allocation; infeasibility is not proven."
                )
            )
            return _build_non_incumbent_plan(
                solver_mode="ortools_cpsat",
                termination_status=term_1,
                problems=problems,
                runtime_ms=runtime_ms,
                weights=w,
                diagnostic=diag,
                pass1_status=term_1,
                pass2_status=None,
            )

        pass1_selected = {pair for pair, var in x_vars.items() if int(solver_1.value(var)) == 1}
        pass1_uncovered_weighted = sum(
            _URGENCY_MULTIPLIER.get(prob.shift.urgency, 2)
            * int(solver_1.value(u_vars[prob.shift.shift_id]))
            for prob in problems
        )
        pass1_max_util = int(solver_1.value(max_util_bp)) if cg_week_entries else 0

        # Pass 2: Fix established Pass 1 urgency-weighted coverage bound & optimize soft costs
        model.add(uncovered_weighted_expr <= pass1_uncovered_weighted)
        for pair, var in x_vars.items():
            model.add_hint(var, 1 if pair in pass1_selected else 0)
        for prob in problems:
            sid = prob.shift.shift_id
            model.add_hint(u_vars[sid], int(solver_1.value(u_vars[sid])))

        travel_expr = sum(
            w.travel_weight * (cand.travel_km or 0) * var
            for (_sid, _gid), var in x_vars.items()
            for cand in [comp_lookup[(_sid, _gid)]]
        )
        overtime_expr = w.overtime_weight * sum(overtime_vars) if overtime_vars else 0
        fairness_expr = w.fairness_weight * max_util_bp if cg_week_entries else 0
        pref_bonus_expr = sum(
            w.preference_weight * cand.preference_score * var
            for (_sid, _gid), var in x_vars.items()
            for cand in [comp_lookup[(_sid, _gid)]]
        )
        continuity_bonus_expr = sum(
            w.continuity_weight * min(5, cand.continuity_visits) * var
            for (_sid, _gid), var in x_vars.items()
            for cand in [comp_lookup[(_sid, _gid)]]
        )
        skill_bonus_expr = sum(
            w.skill_weight * cand.skill_bonus * var
            for (_sid, _gid), var in x_vars.items()
            for cand in [comp_lookup[(_sid, _gid)]]
        )

        model.minimize(
            travel_expr
            + overtime_expr
            + fairness_expr
            - pref_bonus_expr
            - continuity_bonus_expr
            - skill_bonus_expr
        )

        remaining_seconds = max(1e-6, w.max_time_seconds - (perf_counter() - t0))
        raw_status_2, solver_2 = self._pass2_solve_fn(model, remaining_seconds)
        runtime_ms = (perf_counter() - t0) * 1000.0
        term_2 = _ORTOOLS_STATUS_MAP.get(raw_status_2, "UNKNOWN")

        if term_2 in ("OPTIMAL", "FEASIBLE") and solver_2 is not None:
            selected_pairs = {pair for pair, var in x_vars.items() if int(solver_2.value(var)) == 1}
            final_max_util = int(solver_2.value(max_util_bp)) if cg_week_entries else 0
            combined_term: SolverTerminationStatus = (
                "OPTIMAL" if (term_1 == "OPTIMAL" and term_2 == "OPTIMAL") else "FEASIBLE"
            )
        else:
            # Pass 2 timed out (UNKNOWN) or produced no new incumbent: keep Pass 1 incumbent
            selected_pairs = pass1_selected
            final_max_util = pass1_max_util
            combined_term = "FEASIBLE"

        return _assemble_plan(
            solver_mode="ortools_cpsat",
            termination_status=combined_term,
            problems=problems,
            selected_pairs=selected_pairs,
            runtime_ms=runtime_ms,
            weights=w,
            max_util_override=final_max_util,
            pass1_status=term_1,
            pass2_status=term_2,
        )


def compute_candidate_marginal_cost(
    *,
    cand: CandidateComplianceResult,
    weights: SolverWeights,
) -> int:
    """Compute single-candidate soft cost using identical objective weights."""
    travel = weights.travel_weight * (cand.travel_km or 0)
    overtime = weights.overtime_weight * cand.soft_overtime_minutes
    pref = weights.preference_weight * cand.preference_score
    continuity = weights.continuity_weight * min(5, cand.continuity_visits)
    skill = weights.skill_weight * cand.skill_bonus
    return travel + overtime - pref - continuity - skill


def _build_trade_off_summary(
    *,
    cand: CandidateComplianceResult,
    baseline: CandidateComplianceResult | None,
    selected: bool,
) -> str:
    if selected:
        parts = [
            f"{cand.travel_km or 0} km travel",
            f"{cand.continuity_visits} prior client visit(s)",
            f"{cand.projected_week_minutes}/{cand.max_weekly_minutes} min/wk peak projected",
        ]
        if len(cand.weekly_slices) > 1:
            parts.append(f"split across {len(cand.weekly_slices)} weeks")
        if cand.preference_score > 0:
            parts.append("preferred availability")
        return "Selected optimal match (" + ", ".join(parts) + ")"

    if baseline is None:
        return (
            f"Candidate ({cand.travel_km or 0} km travel, "
            f"{cand.projected_week_minutes}/{cand.max_weekly_minutes} min/wk peak)"
        )

    diffs: list[str] = []
    travel_delta = (cand.travel_km or 0) - (baseline.travel_km or 0)
    if travel_delta != 0:
        sign = "+" if travel_delta > 0 else ""
        diffs.append(f"{sign}{travel_delta} km travel")
    cont_delta = cand.continuity_visits - baseline.continuity_visits
    if cont_delta != 0:
        sign = "+" if cont_delta > 0 else ""
        diffs.append(f"{sign}{cont_delta} continuity visit(s)")
    load_delta = cand.projected_week_minutes - baseline.projected_week_minutes
    if load_delta != 0:
        sign = "+" if load_delta > 0 else ""
        diffs.append(f"{sign}{load_delta} min weekly load")
    if cand.preference_score > baseline.preference_score:
        diffs.append("preferred window")
    elif cand.preference_score < baseline.preference_score:
        diffs.append("non-preferred window")
    return "vs top choice: " + (", ".join(diffs) if diffs else "equivalent soft metrics")


def _assemble_plan(
    *,
    solver_mode: SolverMode,
    termination_status: SolverTerminationStatus,
    problems: list[SchedulingProblemInput],
    selected_pairs: set[tuple[UUID, UUID]],
    runtime_ms: float,
    weights: SolverWeights,
    max_util_override: int | None = None,
    non_incumbent_diagnostic: str | None = None,
    pass1_status: SolverTerminationStatus | None = None,
    pass2_status: SolverTerminationStatus | None = None,
) -> OptimizationPlan:
    shift_outcomes: dict[UUID, ShiftOptimizationOutcome] = {}
    total_required = 0
    total_filled = 0

    uncovered_cost = 0
    travel_cost = 0
    overtime_cost = 0
    preference_bonus = 0
    continuity_bonus = 0
    skill_bonus = 0
    max_util_bp = max_util_override or 0

    # Track post-allocation weekly minutes separately per (caregiver, calendar week)
    cg_week_totals: dict[tuple[UUID, str], tuple[int, int, int]] = {}
    for prob in problems:
        shift = prob.shift
        shift_slices = split_interval_by_agency_weeks(
            start_at=shift.start_at,
            end_at=shift.end_at,
            agency_timezone=shift.agency_timezone,
        )
        for cand in prob.compliance.candidates:
            if not cand.eligible:
                continue
            snap = prob.snapshots_by_caregiver[cand.caregiver_id]
            thresh = _resolve_soft_overtime_threshold(shift, snap)
            existing_by_week = compute_existing_minutes_by_week(
                spans=[(sp.start_at, sp.end_at, sp.status) for sp in snap.existing_assignments],
                agency_timezone=shift.agency_timezone,
            )
            is_selected = (shift.shift_id, cand.caregiver_id) in selected_pairs
            for sl in shift_slices:
                key = (cand.caregiver_id, sl.week_key)
                if key not in cg_week_totals:
                    cg_week_totals[key] = (
                        existing_by_week.get(sl.week_key, 0),
                        cand.max_weekly_minutes,
                        thresh,
                    )
                if is_selected:
                    cur_m, cap_m, th_m = cg_week_totals[key]
                    cg_week_totals[key] = (cur_m + sl.minutes, cap_m, th_m)

    for total_m, cap_m, th_m in cg_week_totals.values():
        overtime_cost += weights.overtime_weight * max(0, total_m - th_m)
        if max_util_override is None and cap_m > 0:
            util_bp = (10_000 * total_m + cap_m - 1) // cap_m
            max_util_bp = max(max_util_bp, util_bp)

    has_incumbent = termination_status in ("OPTIMAL", "FEASIBLE")
    for prob in problems:
        shift = prob.shift
        total_required += shift.remaining_slots
        eligible = [c for c in prob.compliance.candidates if c.eligible]

        selected_cands = [c for c in eligible if (shift.shift_id, c.caregiver_id) in selected_pairs]
        selected_cands.sort(
            key=lambda c: (
                compute_candidate_marginal_cost(cand=c, weights=weights),
                c.synthetic_code,
            )
        )
        primary_cand = selected_cands[0] if selected_cands else None

        unselected_cands = [
            c for c in eligible if (shift.shift_id, c.caregiver_id) not in selected_pairs
        ]
        unselected_cands.sort(
            key=lambda c: (
                compute_candidate_marginal_cost(cand=c, weights=weights),
                c.synthetic_code,
            )
        )

        selected_allocs: list[ShiftCandidateAllocation] = []
        for cand in selected_cands:
            travel_cost += weights.travel_weight * (cand.travel_km or 0)
            preference_bonus += weights.preference_weight * cand.preference_score
            continuity_bonus += weights.continuity_weight * min(5, cand.continuity_visits)
            skill_bonus += weights.skill_weight * cand.skill_bonus
            selected_allocs.append(
                _to_allocation(
                    cand=cand,
                    selected=True,
                    baseline=primary_cand,
                    weights=weights,
                )
            )

        ranked_alts = list(selected_allocs)
        for cand in unselected_cands:
            ranked_alts.append(
                _to_allocation(
                    cand=cand,
                    selected=False,
                    baseline=primary_cand,
                    weights=weights,
                )
            )

        filled = len(selected_allocs)
        uncovered = max(0, shift.remaining_slots - filled)
        total_filled += filled
        uncovered_cost += (
            weights.uncovered_weight * _URGENCY_MULTIPLIER.get(shift.urgency, 2) * uncovered
        )

        if not has_incumbent:
            outcome_status: Literal["proposed", "partial", "uncovered", "infeasible"] = (
                "infeasible" if termination_status == "INFEASIBLE" else "uncovered"
            )
        elif filled == shift.remaining_slots:
            outcome_status = "proposed"
        elif filled > 0:
            outcome_status = "partial"
        elif (
            prob.compliance.eligible_count < shift.remaining_slots
            and prob.compliance.eligible_count == 0
        ):
            outcome_status = "infeasible"
        else:
            outcome_status = "uncovered"

        explanation = non_incumbent_diagnostic or prob.compliance.uncovered_explanation
        if outcome_status in ("infeasible", "uncovered") and explanation is None:
            explanation = (
                "No feasible assignment available under joint overlap, sequential travel, "
                "or weekly working-hour limits."
            )
        elif outcome_status == "partial" and explanation is None:
            explanation = (
                f"Partially covered {filled} of {shift.remaining_slots} slot(s) "
                "due to shared schedule, sequential travel, or weekly hour capacity limits."
            )

        shift_outcomes[shift.shift_id] = ShiftOptimizationOutcome(
            shift_id=shift.shift_id,
            external_ref=shift.external_ref,
            urgency=shift.urgency,
            required_slots=shift.remaining_slots,
            filled_slots=filled,
            uncovered_slots=uncovered,
            status=outcome_status,
            selected_allocations=selected_allocs,
            ranked_alternatives=ranked_alts,
            uncovered_explanation=explanation,
            rejected_by_rule=dict(prob.compliance.rejected_by_rule),
            unknown_by_rule=dict(prob.compliance.unknown_by_rule),
        )

    fairness_cost = weights.fairness_weight * max_util_bp if cg_week_totals else 0
    total_objective = (
        uncovered_cost
        + travel_cost
        + overtime_cost
        + fairness_cost
        - preference_bonus
        - continuity_bonus
        - skill_bonus
    )

    if not has_incumbent:
        coverage_outcome: CoverageOutcome = "uncovered"
        plan_status: PlanStatus = (
            "unknown"
            if termination_status == "UNKNOWN"
            else ("model_invalid" if termination_status == "MODEL_INVALID" else "infeasible")
        )
    elif total_filled == total_required:
        coverage_outcome = "full"
        plan_status = "optimal" if termination_status == "OPTIMAL" else "feasible"
    elif total_filled > 0:
        coverage_outcome = "partial"
        plan_status = "partial"
    else:
        coverage_outcome = "uncovered"
        any_proven_infeasible = any(out.status == "infeasible" for out in shift_outcomes.values())
        plan_status = "infeasible" if any_proven_infeasible else "uncovered"

    return OptimizationPlan(
        solver_mode=solver_mode,
        solver_termination_status=termination_status,
        coverage_outcome=coverage_outcome,
        solver_status=plan_status,
        runtime_ms=runtime_ms,
        total_required_slots=total_required,
        total_filled_slots=total_filled,
        objective_breakdown=ObjectiveBreakdown(
            total_objective=total_objective,
            uncovered_cost=uncovered_cost,
            travel_cost=travel_cost,
            overtime_cost=overtime_cost,
            fairness_cost=fairness_cost,
            preference_bonus=preference_bonus,
            continuity_bonus=continuity_bonus,
            skill_bonus=skill_bonus,
            max_utilization_bp=max_util_bp,
        ),
        shift_outcomes=shift_outcomes,
        pass1_termination_status=pass1_status,
        pass2_termination_status=pass2_status,
    )


def _build_non_incumbent_plan(
    *,
    solver_mode: SolverMode,
    termination_status: SolverTerminationStatus,
    problems: list[SchedulingProblemInput],
    runtime_ms: float,
    weights: SolverWeights,
    diagnostic: str,
    pass1_status: SolverTerminationStatus | None = None,
    pass2_status: SolverTerminationStatus | None = None,
) -> OptimizationPlan:
    return _assemble_plan(
        solver_mode=solver_mode,
        termination_status=termination_status,
        problems=problems,
        selected_pairs=set(),
        runtime_ms=runtime_ms,
        weights=weights,
        max_util_override=0,
        non_incumbent_diagnostic=diagnostic,
        pass1_status=pass1_status,
        pass2_status=pass2_status,
    )


def _to_allocation(
    *,
    cand: CandidateComplianceResult,
    selected: bool,
    baseline: CandidateComplianceResult | None,
    weights: SolverWeights,
) -> ShiftCandidateAllocation:
    return ShiftCandidateAllocation(
        caregiver_id=cand.caregiver_id,
        synthetic_code=cand.synthetic_code,
        display_name=cand.display_name,
        home_region=cand.home_region,
        selected=selected,
        marginal_cost=compute_candidate_marginal_cost(cand=cand, weights=weights),
        travel_km=cand.travel_km or 0,
        travel_minutes=cand.travel_minutes or 0,
        existing_week_minutes=cand.existing_week_minutes,
        projected_week_minutes=cand.projected_week_minutes,
        max_weekly_minutes=cand.max_weekly_minutes,
        soft_overtime_minutes=cand.soft_overtime_minutes,
        preference_score=cand.preference_score,
        continuity_visits=cand.continuity_visits,
        skill_bonus=cand.skill_bonus,
        trade_off_summary=_build_trade_off_summary(
            cand=cand,
            baseline=baseline,
            selected=selected,
        ),
    )
