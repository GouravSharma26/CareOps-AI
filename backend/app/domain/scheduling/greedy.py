"""Deterministic greedy scheduling baseline honoring all hard compliance rules."""

from collections import defaultdict
from time import perf_counter
from typing import Any
from uuid import UUID

from app.domain.scheduling.optimizer import (
    _URGENCY_MULTIPLIER,
    OptimizationPlan,
    SchedulingProblemInput,
    SolverWeights,
    _assemble_plan,
)
from app.domain.scheduling.travel import (
    ScheduleNode,
    collect_caregiver_fixed_nodes,
    count_merged_sequence_violations,
    is_shift_insertable_in_merged_sequence,
)
from app.domain.scheduling.types import (
    CandidateComplianceResult,
    CaregiverCandidateSnapshot,
    ShiftSchedulingContext,
)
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

        snaps_by_cg: dict[UUID, list[CaregiverCandidateSnapshot]] = defaultdict(list)
        settings_by_cg: dict[UUID, dict[str, Any]] = {}
        for prob in ordered:
            for cg_id, snap in prob.snapshots_by_caregiver.items():
                snaps_by_cg[cg_id].append(snap)
                if cg_id not in settings_by_cg:
                    settings_by_cg[cg_id] = prob.shift.agency_settings
        fixed_nodes_by_cg: dict[UUID, list[ScheduleNode]] = {
            cg_id: collect_caregiver_fixed_nodes(
                snapshots=snaps,
                default_agency_settings=settings_by_cg.get(cg_id),
            )
            for cg_id, snaps in snaps_by_cg.items()
        }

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

                # Hard overlap + consecutive travel check across merged fixed + selected schedule
                if not is_shift_insertable_in_merged_sequence(
                    fixed_nodes=fixed_nodes_by_cg.get(cand.caregiver_id, []),
                    existing_batch_shifts=batch_shifts_by_cg[cand.caregiver_id],
                    candidate_shift=shift,
                ):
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

        # Defensive guarantee: never emit a merged existing+selected schedule with violations.
        for cg_id, cg_shifts in batch_shifts_by_cg.items():
            if (
                count_merged_sequence_violations(
                    fixed_nodes=fixed_nodes_by_cg.get(cg_id, []),
                    selected_shifts=cg_shifts,
                )
                > 0
            ):
                for dropped in cg_shifts:
                    selected_pairs.discard((dropped.shift_id, cg_id))

        runtime_ms = (perf_counter() - t0) * 1000.0
        return _assemble_plan(
            solver_mode="greedy_baseline",
            termination_status="FEASIBLE",
            problems=problems,
            selected_pairs=selected_pairs,
            runtime_ms=runtime_ms,
            weights=self._weights,
        )
