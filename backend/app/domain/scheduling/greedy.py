"""Deterministic greedy scheduling baseline honoring all hard compliance rules."""

from collections import defaultdict
from datetime import datetime
from time import perf_counter
from uuid import UUID

from app.domain.scheduling.optimizer import (
    _URGENCY_MULTIPLIER,
    OptimizationPlan,
    SchedulingProblemInput,
    SolverWeights,
    _assemble_plan,
)
from app.domain.scheduling.retrieval import compute_agency_week_bounds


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
                solver_raw_optimal=True,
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

        batch_intervals: dict[UUID, list[tuple[datetime, datetime]]] = defaultdict(list)
        batch_week_added: dict[tuple[UUID, str], int] = defaultdict(int)
        selected_pairs: set[tuple[UUID, UUID]] = set()

        for prob in ordered:
            shift = prob.shift
            week_key = compute_agency_week_bounds(
                reference_utc=shift.start_at,
                agency_timezone=shift.agency_timezone,
            )[0].isoformat()

            eligible = [c for c in prob.compliance.candidates if c.eligible]
            eligible.sort(
                key=lambda c: (
                    c.travel_km if c.travel_km is not None else 9999,
                    -c.continuity_visits,
                    c.existing_week_minutes + batch_week_added[(c.caregiver_id, week_key)],
                    -c.preference_score,
                    -c.skill_bonus,
                    c.synthetic_code,
                )
            )

            chosen_for_shift = 0
            for cand in eligible:
                if chosen_for_shift >= shift.remaining_slots:
                    break
                if (shift.shift_id, cand.caregiver_id) in selected_pairs:
                    continue

                overlaps_batch = any(
                    shift.end_at > ex_s and shift.start_at < ex_e
                    for ex_s, ex_e in batch_intervals[cand.caregiver_id]
                )
                if overlaps_batch:
                    continue

                used_mins = (
                    cand.existing_week_minutes + batch_week_added[(cand.caregiver_id, week_key)]
                )
                if used_mins + shift.duration_minutes > cand.max_weekly_minutes:
                    continue

                selected_pairs.add((shift.shift_id, cand.caregiver_id))
                batch_intervals[cand.caregiver_id].append((shift.start_at, shift.end_at))
                batch_week_added[(cand.caregiver_id, week_key)] += shift.duration_minutes
                chosen_for_shift += 1

        runtime_ms = (perf_counter() - t0) * 1000.0
        return _assemble_plan(
            solver_mode="greedy_baseline",
            solver_raw_optimal=True,
            problems=problems,
            selected_pairs=selected_pairs,
            runtime_ms=runtime_ms,
            weights=self._weights,
        )
