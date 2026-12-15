"""Deterministic greedy scheduling baseline honoring all hard compliance rules."""

from collections import defaultdict
from time import perf_counter
from uuid import UUID

from app.domain.scheduling.optimizer import (
    _URGENCY_MULTIPLIER,
    OptimizationPlan,
    SchedulingProblemInput,
    SolverWeights,
    _assemble_plan,
)
from app.domain.scheduling.travel import are_batch_shifts_sequentially_compatible
from app.domain.scheduling.types import CandidateComplianceResult, ShiftSchedulingContext
from app.domain.scheduling.week_time import (
    WeekIntervalSlice,
    compute_existing_minutes_by_week,
    split_interval_by_agency_weeks,
)


class GreedyScheduler:
    """Myopic greedy baseline matching shifts one-by-one while enforcing hard constraints."""

    def __init__(self, weights: SolverWeights | None = None) -> None:
        self._weights = weights or SolverWeights()

    def solve(self, problems: list[SchedulingProblemInput]) -> OptimizationPlan:
        """Select locally lowest-cost compliant caregivers without global reallocation."""
        t0 = perf_counter()
        if not problems:
            return _assemble_plan(
                solver_mode="greedy_baseline",
                termination_status="OPTIMAL",
                problems=[],
                selected_pairs=set(),
                runtime_ms=0.0,
                weights=self._weights,
            )

        ordered = sorted(
            problems,
            key=lambda p: (
                -_URGENCY_MULTIPLIER.get(p.shift.urgency, 2),
                p.shift.start_at,
                p.shift.external_ref,
            ),
        )

        batch_shifts_by_cg: dict[UUID, list[ShiftSchedulingContext]] = defaultdict(list)
        batch_week_added: dict[tuple[UUID, str], int] = defaultdict(int)
        selected_pairs: set[tuple[UUID, UUID]] = set()

        for prob in ordered:
            shift = prob.shift
            shift_slices = split_interval_by_agency_weeks(
                start_at=shift.start_at,
                end_at=shift.end_at,
                agency_timezone=shift.agency_timezone,
            )

            eligible = [c for c in prob.compliance.candidates if c.eligible]

            def _greedy_sort_key(
                cand: CandidateComplianceResult,
                cur_prob: SchedulingProblemInput = prob,
                cur_shift: ShiftSchedulingContext = shift,
                cur_slices: list[WeekIntervalSlice] = shift_slices,
            ) -> tuple[int, int, int, int, int, str]:
                # Compute bottleneck projected week minutes including prior greedy choices
                snap = cur_prob.snapshots_by_caregiver[cand.caregiver_id]
                ex_by_wk = compute_existing_minutes_by_week(
                    spans=[(sp.start_at, sp.end_at, sp.status) for sp in snap.existing_assignments],
                    agency_timezone=cur_shift.agency_timezone,
                )
                peak_proj = max(
                    (
                        ex_by_wk.get(sl.week_key, 0)
                        + batch_week_added[(cand.caregiver_id, sl.week_key)]
                        + sl.minutes
                        for sl in cur_slices
                    ),
                    default=0,
                )
                return (
                    cand.travel_km if cand.travel_km is not None else 9999,
                    -cand.continuity_visits,
                    peak_proj,
                    -cand.preference_score,
                    -cand.skill_bonus,
                    cand.synthetic_code,
                )

            eligible.sort(key=_greedy_sort_key)

            chosen_for_shift = 0
            for cand in eligible:
                if chosen_for_shift >= shift.remaining_slots:
                    break
                if (shift.shift_id, cand.caregiver_id) in selected_pairs:
                    continue

                # Hard overlap + directional sequential travel check shared with CP-SAT
                incompatible = any(
                    not are_batch_shifts_sequentially_compatible(
                        start_a=prior.start_at,
                        end_a=prior.end_at,
                        region_a=prior.service_region,
                        start_b=shift.start_at,
                        end_b=shift.end_at,
                        region_b=shift.service_region,
                        agency_settings=shift.agency_settings,
                        client_a=prior.client_id,
                        client_b=shift.client_id,
                    )
                    for prior in batch_shifts_by_cg[cand.caregiver_id]
                )
                if incompatible:
                    continue

                snap = prob.snapshots_by_caregiver[cand.caregiver_id]
                ex_by_wk = compute_existing_minutes_by_week(
                    spans=[(sp.start_at, sp.end_at, sp.status) for sp in snap.existing_assignments],
                    agency_timezone=shift.agency_timezone,
                )
                exceeds_week_cap = any(
                    ex_by_wk.get(sl.week_key, 0)
                    + batch_week_added[(cand.caregiver_id, sl.week_key)]
                    + sl.minutes
                    > cand.max_weekly_minutes
                    for sl in shift_slices
                )
                if exceeds_week_cap:
                    continue

                selected_pairs.add((shift.shift_id, cand.caregiver_id))
                batch_shifts_by_cg[cand.caregiver_id].append(shift)
                for sl in shift_slices:
                    batch_week_added[(cand.caregiver_id, sl.week_key)] += sl.minutes
                chosen_for_shift += 1

        runtime_ms = (perf_counter() - t0) * 1000.0
        return _assemble_plan(
            solver_mode="greedy_baseline",
            termination_status="FEASIBLE",
            problems=problems,
            selected_pairs=selected_pairs,
            runtime_ms=runtime_ms,
            weights=self._weights,
        )
