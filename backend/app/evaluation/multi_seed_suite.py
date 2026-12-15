"""Reproducible 50+ seed multi-scenario evaluation suite for Greedy vs OR-Tools CP-SAT."""

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from random import Random
from typing import Any, Literal
from uuid import UUID, uuid5

from pydantic import BaseModel

from app.domain.scheduling import (
    CaregiverCandidateSnapshot,
    CredentialRequirementSpec,
    DeterministicComplianceEngine,
    ExistingAssignmentSpan,
    SchedulingProblemInput,
    ShiftSchedulingContext,
    SkillRequirementSpec,
    SolverWeights,
)
from app.evaluation.scheduling_benchmark import run_paired_benchmark
from app.schemas.scheduling import StrategyBenchmarkMetricsRead

ScenarioFamily = Literal[
    "high_contention",
    "multi_week_cross",
    "sparse_availability",
    "multi_staff",
    "credential_expiry",
    "high_weekly_workload",
    "urgency_skew",
    "sequential_travel",
]

SCENARIO_FAMILIES: tuple[ScenarioFamily, ...] = (
    "high_contention",
    "multi_week_cross",
    "sparse_availability",
    "multi_staff",
    "credential_expiry",
    "high_weekly_workload",
    "urgency_skew",
    "sequential_travel",
)

_REGIONS = ("Northside", "Midtown", "Westgate", "Eastview")


class SeededRunSummary(BaseModel):
    """Summary metrics recorded for one seeded scenario run."""

    seed: int
    scenario_family: ScenarioFamily
    greedy: StrategyBenchmarkMetricsRead
    ortools_cpsat: StrategyBenchmarkMetricsRead


class StrategyAggregateSummary(BaseModel):
    """Aggregated evaluation metrics across multiple seeded runs."""

    runs: int
    termination_counts: dict[str, int]
    mean_fill_rate: float
    total_compliance_violations: int
    mean_travel_km: float
    mean_soft_overtime_minutes: float
    mean_utilization_stddev_bp: float
    mean_runtime_ms: float
    mean_total_objective: float


class ScenarioAggregateSummary(BaseModel):
    """Per-scenario comparison of Greedy baseline vs OR-Tools CP-SAT."""

    scenario_family: ScenarioFamily
    runs: int
    cpsat_wins: int
    ties: int
    greedy_metrics: StrategyAggregateSummary
    cpsat_metrics: StrategyAggregateSummary


class MultiSeedSuiteReport(BaseModel):
    """Complete reproducible multi-seed benchmark suite report."""

    suite_version: str
    num_seeds: int
    base_seed: int
    report_checksum: str
    overall_greedy: StrategyAggregateSummary
    overall_cpsat: StrategyAggregateSummary
    cpsat_win_count: int
    cpsat_tie_count: int
    greedy_win_count: int
    by_scenario: list[ScenarioAggregateSummary]


def _uid(seed: int, label: str) -> UUID:
    return uuid5(UUID("00000000-0000-0000-0000-000000000031"), f"{seed}:{label}")


def build_seeded_scenario(
    *,
    seed: int,
    scenario_family: ScenarioFamily,
) -> list[SchedulingProblemInput]:
    """Deterministically synthesize a parameterized scheduling problem set for `seed`."""
    rng = Random(seed)  # noqa: S311
    agency_id = _uid(seed, "agency")
    skill_adl = _uid(seed, "skill-adl")
    skill_mem = _uid(seed, "skill-mem")

    # Vary week anchor including Sun->Mon crossings and DST spring-forward/fall-back dates
    anchor_choices = (
        datetime(2026, 12, 20, 22, 0, tzinfo=UTC),  # Sun evening New York -> Mon crossing
        datetime(2026, 3, 8, 5, 0, tzinfo=UTC),  # US DST spring-forward week
        datetime(2026, 11, 1, 4, 0, tzinfo=UTC),  # US DST fall-back week
    )
    anchor = (
        anchor_choices[seed % len(anchor_choices)]
        if scenario_family == "multi_week_cross"
        else datetime(2026, 12, 16, 13, 0, tzinfo=UTC) + timedelta(days=seed % 5)
    )

    tz_name = "America/New_York"
    agency_settings: dict[str, Any] = {
        "max_travel_km": 35,
        "soft_overtime_threshold_minutes": 1800,
        "region_distances": {
            "Northside->Eastview": {"distance_km": 18, "travel_minutes": 35},
            "Eastview->Northside": {"distance_km": 18, "travel_minutes": 15},
            "Westgate->Eastview": {"distance_km": 24, "travel_minutes": 45},
            "Eastview->Westgate": {"distance_km": 24, "travel_minutes": 25},
        },
    }

    num_cgs = 5 + (seed % 4)
    if scenario_family in ("high_contention", "sequential_travel"):
        num_cgs = 4 + (seed % 3)

    cg_snaps: list[CaregiverCandidateSnapshot] = []
    for g_idx in range(num_cgs):
        cg_id = _uid(seed, f"cg-{g_idx}")
        home_region = _REGIONS[(g_idx + seed) % len(_REGIONS)]
        max_weekly = 1200 if scenario_family == "high_weekly_workload" else 2400

        creds: dict[str, list[dict[str, Any]]] = {}
        # Deterministic credential anomalies in credential_expiry family
        if scenario_family == "credential_expiry" and g_idx == 0:
            creds = {}  # Missing -> fail-closed unknown
        elif scenario_family == "credential_expiry" and g_idx == 1:
            creds = {
                "CPR_FIRST_AID": [
                    {
                        "id": _uid(seed, f"cpr-{g_idx}"),
                        "status": "valid",
                        "issued_at": anchor - timedelta(days=90),
                        "expires_at": anchor + timedelta(minutes=30),  # Expires mid-shift!
                        "invalidated_at": None,
                    }
                ],
                "BACKGROUND_CHECK": [
                    {
                        "id": _uid(seed, f"bg-{g_idx}"),
                        "status": "valid",
                        "issued_at": anchor - timedelta(days=90),
                        "expires_at": anchor + timedelta(days=120),
                        "invalidated_at": None,
                    }
                ],
            }
        else:
            creds = {
                "CPR_FIRST_AID": [
                    {
                        "id": _uid(seed, f"cpr-{g_idx}"),
                        "status": "valid",
                        "issued_at": anchor - timedelta(days=60),
                        "expires_at": anchor + timedelta(days=180),
                        "invalidated_at": None,
                    }
                ],
                "BACKGROUND_CHECK": [
                    {
                        "id": _uid(seed, f"bg-{g_idx}"),
                        "status": "valid",
                        "issued_at": anchor - timedelta(days=60),
                        "expires_at": anchor + timedelta(days=180),
                        "invalidated_at": None,
                    }
                ],
            }

        # Availability construction
        avail: list[dict[str, Any]] = []
        if scenario_family == "sparse_availability":
            # Half the caregivers only available for earlier slot, creating scarcity/gaps
            if g_idx % 2 == 0:
                avail.append(
                    {
                        "id": _uid(seed, f"av-{g_idx}-a"),
                        "start_at": anchor,
                        "end_at": anchor + timedelta(hours=5),
                        "availability_status": "available" if rng.random() > 0.3 else "preferred",
                    }
                )
            else:
                avail.append(
                    {
                        "id": _uid(seed, f"av-{g_idx}-b"),
                        "start_at": anchor + timedelta(hours=2),
                        "end_at": anchor + timedelta(hours=10),
                        "availability_status": "available",
                    }
                )
            if g_idx == num_cgs - 1:
                avail.append(
                    {
                        "id": _uid(seed, f"av-{g_idx}-unav"),
                        "start_at": anchor + timedelta(hours=1),
                        "end_at": anchor + timedelta(hours=2),
                        "availability_status": "unavailable",
                    }
                )
        elif scenario_family == "high_contention":
            # Mirror contention: first half restricted to early slot; second half full horizon
            avail.append(
                {
                    "id": _uid(seed, f"av-{g_idx}-hc"),
                    "start_at": anchor,
                    "end_at": anchor + timedelta(hours=4 if g_idx % 2 == 0 else 12),
                    "availability_status": "available",
                }
            )
        else:
            avail.append(
                {
                    "id": _uid(seed, f"av-{g_idx}-full"),
                    "start_at": anchor - timedelta(hours=12),
                    "end_at": anchor + timedelta(hours=72),
                    "availability_status": "preferred" if (g_idx + seed) % 3 == 0 else "available",
                }
            )

        existing: list[ExistingAssignmentSpan] = []
        if scenario_family == "high_weekly_workload":
            # Put substantial hours earlier in week of `anchor` so cap/soft-OT triggers activate
            prior_mins = 720 + ((g_idx * 180 + seed * 30) % 420)
            existing.append(
                ExistingAssignmentSpan(
                    assignment_id=_uid(seed, f"ex-{g_idx}"),
                    shift_id=_uid(seed, f"ex-sh-{g_idx}"),
                    client_id=_uid(seed, "prior-client"),
                    status="completed",
                    start_at=anchor - timedelta(days=1, hours=prior_mins // 60),
                    end_at=anchor - timedelta(days=1),
                    service_region=home_region,
                )
            )
        elif scenario_family == "sequential_travel" and g_idx == 0:
            # Tight prior shift ending 15 min before target start in Westgate
            existing.append(
                ExistingAssignmentSpan(
                    assignment_id=_uid(seed, f"seq-ex-{g_idx}"),
                    shift_id=_uid(seed, f"seq-sh-{g_idx}"),
                    client_id=_uid(seed, "seq-prior-client"),
                    status="confirmed",
                    start_at=anchor - timedelta(hours=3, minutes=15),
                    end_at=anchor - timedelta(minutes=15),
                    service_region="Westgate",
                )
            )

        skills = {skill_adl: 3 + (g_idx % 3)}
        if g_idx % 2 == 0 or scenario_family != "multi_staff":
            skills[skill_mem] = 3 + ((g_idx + seed) % 3)

        cg_snaps.append(
            CaregiverCandidateSnapshot(
                caregiver_id=cg_id,
                agency_id=agency_id,
                synthetic_code=f"CG-{seed:02d}-{g_idx:02d}",
                display_name=f"Synthetic CG {g_idx}",
                status="active",
                home_region=home_region,
                max_weekly_minutes=max_weekly,
                skills_by_id=skills,
                verified_skills_by_id={k: True for k in skills},
                credentials_by_type=creds,
                availability_windows=avail,
                existing_assignments=existing,
                client_continuity_visits={
                    _uid(seed, f"client-{g_idx % 3}"): (1 + (seed % 3)) if g_idx % 2 == 0 else 0
                },
            )
        )

    shifts: list[ShiftSchedulingContext] = []
    num_shifts = 4 + (seed % 3)
    urgencies = ("low", "medium", "high", "critical")

    for sh_idx in range(num_shifts):
        if scenario_family == "high_contention":
            sh_start = anchor + timedelta(hours=sh_idx % 2)
            duration_h = 4
            reg = _REGIONS[0]
        elif scenario_family == "multi_week_cross":
            # Sun 22:00 NYC is 03:00 UTC Mon (+1d) or exact boundary depending on DST
            sh_start = anchor + timedelta(hours=sh_idx * 5)
            duration_h = 5 + (sh_idx % 3)
            reg = _REGIONS[sh_idx % len(_REGIONS)]
        elif scenario_family == "sequential_travel":
            # Back-to-back and 15-min gap cross-region shifts requiring travel feasibility checks
            sh_start = anchor if sh_idx == 0 else anchor + timedelta(hours=4, minutes=15 * sh_idx)
            duration_h = 4
            reg = "Eastview" if sh_idx % 2 == 1 else "Northside"
        else:
            sh_start = anchor + timedelta(hours=(sh_idx % 3) * 4)
            duration_h = 4
            reg = _REGIONS[(sh_idx + seed) % len(_REGIONS)]

        sh_end = sh_start + timedelta(hours=duration_h)
        req_staff = 2 if (scenario_family == "multi_staff" and sh_idx == 0) else 1
        urgency = (
            urgencies[(sh_idx * 3 + seed) % len(urgencies)]
            if scenario_family == "urgency_skew"
            else ("high" if sh_idx == 0 else "medium")
        )
        shifts.append(
            ShiftSchedulingContext(
                shift_id=_uid(seed, f"shift-{sh_idx}"),
                agency_id=agency_id,
                agency_timezone=tz_name,
                agency_settings=agency_settings,
                client_id=_uid(seed, f"client-{sh_idx % 3}"),
                external_ref=f"EV-{seed:02d}-{sh_idx:02d}",
                start_at=sh_start,
                end_at=sh_end,
                duration_minutes=duration_h * 60,
                service_region=reg,
                status="uncovered",
                urgency=urgency,
                required_staff_count=req_staff,
                confirmed_staff_count=0,
                remaining_slots=req_staff,
                shift_version=1,
                skill_requirements=[
                    SkillRequirementSpec(skill_adl, "ADL_SUPPORT", "ADL Support", 2, True)
                ],
                credential_requirements=[
                    CredentialRequirementSpec("CPR_FIRST_AID", True),
                    CredentialRequirementSpec("BACKGROUND_CHECK", True),
                ],
                active_assignment_caregiver_ids=frozenset(),
            )
        )

    compliance = DeterministicComplianceEngine()
    snap_map = {c.caregiver_id: c for c in cg_snaps}
    return [
        SchedulingProblemInput(
            shift=ctx,
            snapshots_by_caregiver=snap_map,
            compliance=compliance.evaluate_shift(
                shift=ctx,
                candidates=cg_snaps,
                batch_mode=len(shifts) > 1,
            ),
        )
        for ctx in shifts
    ]


def _aggregate_strategy_metrics(
    items: list[StrategyBenchmarkMetricsRead],
) -> StrategyAggregateSummary:
    n = max(1, len(items))
    term_counts: dict[str, int] = defaultdict(int)
    for item in items:
        term_counts[item.solver_termination_status] += 1
    return StrategyAggregateSummary(
        runs=len(items),
        termination_counts=dict(sorted(term_counts.items())),
        mean_fill_rate=round(sum(i.slot_fill_rate for i in items) / n, 4),
        total_compliance_violations=sum(i.compliance_violations for i in items),
        mean_travel_km=round(sum(i.mean_travel_km for i in items) / n, 2),
        mean_soft_overtime_minutes=round(sum(i.total_soft_overtime_minutes for i in items) / n, 2),
        mean_utilization_stddev_bp=round(
            sum(i.workload_utilization_stddev_bp for i in items) / n, 2
        ),
        mean_runtime_ms=round(sum(i.solver_runtime_ms for i in items) / n, 3),
        mean_total_objective=round(
            sum(i.objective_breakdown.total_objective for i in items) / n, 2
        ),
    )


def run_multi_seed_evaluation_suite(
    *,
    num_seeds: int = 50,
    base_seed: int = 1,
    weights: SolverWeights | None = None,
) -> MultiSeedSuiteReport:
    """Run deterministic paired evaluation across `num_seeds` spanning all 8 scenario types."""
    by_family: dict[ScenarioFamily, list[SeededRunSummary]] = defaultdict(list)
    all_greedy: list[StrategyBenchmarkMetricsRead] = []
    all_cpsat: list[StrategyBenchmarkMetricsRead] = []
    cpsat_wins = 0
    ties = 0
    greedy_wins = 0

    for offset in range(num_seeds):
        seed = base_seed + offset
        family = SCENARIO_FAMILIES[offset % len(SCENARIO_FAMILIES)]
        problems = build_seeded_scenario(seed=seed, scenario_family=family)
        bench = run_paired_benchmark(
            problems=problems,
            dataset_name=f"m31-suite:{family}:seed={seed}",
            profile=family,
            seed=seed,
            retrieval_recall=1.0,
            weights=weights,
        )
        run_rec = SeededRunSummary(
            seed=seed,
            scenario_family=family,
            greedy=bench.greedy,
            ortools_cpsat=bench.ortools_cpsat,
        )
        by_family[family].append(run_rec)
        all_greedy.append(bench.greedy)
        all_cpsat.append(bench.ortools_cpsat)

        g_obj = bench.greedy.objective_breakdown.total_objective
        c_obj = bench.ortools_cpsat.objective_breakdown.total_objective
        if c_obj < g_obj:
            cpsat_wins += 1
        elif c_obj == g_obj:
            ties += 1
        else:
            greedy_wins += 1

    scenario_summaries: list[ScenarioAggregateSummary] = []
    for fam in SCENARIO_FAMILIES:
        recs = by_family[fam]
        if not recs:
            continue
        fam_wins = sum(
            1
            for r in recs
            if r.ortools_cpsat.objective_breakdown.total_objective
            < r.greedy.objective_breakdown.total_objective
        )
        fam_ties = sum(
            1
            for r in recs
            if r.ortools_cpsat.objective_breakdown.total_objective
            == r.greedy.objective_breakdown.total_objective
        )
        scenario_summaries.append(
            ScenarioAggregateSummary(
                scenario_family=fam,
                runs=len(recs),
                cpsat_wins=fam_wins,
                ties=fam_ties,
                greedy_metrics=_aggregate_strategy_metrics([r.greedy for r in recs]),
                cpsat_metrics=_aggregate_strategy_metrics([r.ortools_cpsat for r in recs]),
            )
        )

    overall_greedy = _aggregate_strategy_metrics(all_greedy)
    overall_cpsat = _aggregate_strategy_metrics(all_cpsat)

    digest_payload = {
        "num_seeds": num_seeds,
        "base_seed": base_seed,
        "cpsat_wins": cpsat_wins,
        "ties": ties,
        "greedy_wins": greedy_wins,
        "overall_greedy_obj": overall_greedy.mean_total_objective,
        "overall_cpsat_obj": overall_cpsat.mean_total_objective,
        "overall_greedy_fill": overall_greedy.mean_fill_rate,
        "overall_cpsat_fill": overall_cpsat.mean_fill_rate,
    }
    checksum = hashlib.sha256(
        json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return MultiSeedSuiteReport(
        suite_version="m3.1-multi-seed-v1",
        num_seeds=num_seeds,
        base_seed=base_seed,
        report_checksum=checksum,
        overall_greedy=overall_greedy,
        overall_cpsat=overall_cpsat,
        cpsat_win_count=cpsat_wins,
        cpsat_tie_count=ties,
        greedy_win_count=greedy_wins,
        by_scenario=scenario_summaries,
    )
