"""Offline unit tests for Milestone 3 Scheduling Intelligence engines & evaluation."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from ortools.sat.python import cp_model
from pydantic import SecretStr

from app.domain.scheduling import (
    CaregiverCandidateSnapshot,
    CPSATScheduler,
    CredentialRequirementSpec,
    DeterministicComplianceEngine,
    ExistingAssignmentSpan,
    GreedyScheduler,
    SchedulingProblemInput,
    ShiftSchedulingContext,
    SkillRequirementSpec,
    SolverWeights,
    collect_caregiver_fixed_nodes,
    compute_existing_minutes_by_week,
    count_merged_sequence_violations,
    split_interval_by_agency_weeks,
)
from app.evaluation.multi_seed_suite import run_multi_seed_evaluation_suite
from app.evaluation.scheduling_benchmark import (
    benchmark_synthetic_profile,
    build_contention_stress_problems,
    build_multi_stop_travel_stress_problems,
    evaluate_plan_metrics,
    run_paired_benchmark,
)
from app.infrastructure.config import Settings
from app.main import create_app


def _make_shift(
    *,
    agency_id: UUID | None = None,
    shift_id: UUID | None = None,
    client_id: UUID | None = None,
    start_at: datetime | None = None,
    duration_hours: int = 4,
    service_region: str = "North",
    required_staff_count: int = 1,
    confirmed_staff_count: int = 0,
    urgency: str = "high",
    skill_requirements: list[SkillRequirementSpec] | None = None,
    credential_requirements: list[CredentialRequirementSpec] | None = None,
    active_assignment_caregiver_ids: frozenset[UUID] = frozenset(),
    agency_timezone: str = "America/New_York",
    agency_settings: dict[str, object] | None = None,
) -> ShiftSchedulingContext:
    start = start_at or datetime(2026, 12, 16, 14, 0, tzinfo=UTC)
    end = start + timedelta(hours=duration_hours)
    return ShiftSchedulingContext(
        shift_id=shift_id or uuid4(),
        agency_id=agency_id or uuid4(),
        agency_timezone=agency_timezone,
        agency_settings=dict(agency_settings or {}),
        client_id=client_id or uuid4(),
        external_ref="SHF-UNIT-001",
        start_at=start,
        end_at=end,
        duration_minutes=duration_hours * 60,
        service_region=service_region,
        status="open",
        urgency=urgency,
        required_staff_count=required_staff_count,
        confirmed_staff_count=confirmed_staff_count,
        remaining_slots=max(0, required_staff_count - confirmed_staff_count),
        shift_version=1,
        skill_requirements=skill_requirements or [],
        credential_requirements=credential_requirements
        if credential_requirements is not None
        else [
            CredentialRequirementSpec("CPR_FIRST_AID", True),
            CredentialRequirementSpec("BACKGROUND_CHECK", True),
        ],
        active_assignment_caregiver_ids=active_assignment_caregiver_ids,
    )


def _valid_creds(shift_start: datetime, shift_end: datetime) -> dict[str, list[dict[str, object]]]:
    return {
        "CPR_FIRST_AID": [
            {
                "id": uuid4(),
                "status": "valid",
                "issued_at": shift_start - timedelta(days=30),
                "expires_at": shift_end + timedelta(days=90),
                "invalidated_at": None,
            }
        ],
        "BACKGROUND_CHECK": [
            {
                "id": uuid4(),
                "status": "valid",
                "issued_at": shift_start - timedelta(days=60),
                "expires_at": shift_end + timedelta(days=180),
                "invalidated_at": None,
            }
        ],
    }


def _make_candidate(
    *,
    shift: ShiftSchedulingContext,
    caregiver_id: UUID | None = None,
    code: str = "CG-101",
    status: str = "active",
    home_region: str = "North",
    max_weekly_minutes: int = 2400,
    skills_by_id: dict[UUID, int] | None = None,
    verified_skills_by_id: dict[UUID, bool] | None = None,
    credentials_by_type: dict[str, list[dict[str, object]]] | None = None,
    availability_windows: list[dict[str, object]] | None = None,
    existing_assignments: list[ExistingAssignmentSpan] | None = None,
    adjacent_assignments: list[ExistingAssignmentSpan] | None = None,
    client_continuity_visits: dict[UUID, int] | None = None,
) -> CaregiverCandidateSnapshot:
    return CaregiverCandidateSnapshot(
        caregiver_id=caregiver_id or uuid4(),
        agency_id=shift.agency_id,
        synthetic_code=code,
        display_name=f"Caregiver {code}",
        status=status,
        home_region=home_region,
        max_weekly_minutes=max_weekly_minutes,
        skills_by_id=skills_by_id or {},
        verified_skills_by_id=verified_skills_by_id or {},
        credentials_by_type=(
            credentials_by_type
            if credentials_by_type is not None
            else _valid_creds(shift.start_at, shift.end_at)
        ),
        availability_windows=(
            availability_windows
            if availability_windows is not None
            else [
                {
                    "id": uuid4(),
                    "start_at": shift.start_at - timedelta(hours=1),
                    "end_at": shift.end_at + timedelta(hours=1),
                    "availability_status": "available",
                }
            ]
        ),
        existing_assignments=existing_assignments or [],
        adjacent_assignments=adjacent_assignments or [],
        client_continuity_visits=client_continuity_visits or {},
    )


def test_compliance_happy_path_and_soft_features() -> None:
    skill_req = SkillRequirementSpec(
        skill_id=uuid4(),
        skill_code="DEMENTIA_CARE",
        skill_name="Dementia Care",
        minimum_proficiency=3,
        is_mandatory=True,
    )
    opt_skill = SkillRequirementSpec(
        skill_id=uuid4(),
        skill_code="VITALS_MONITOR",
        skill_name="Vitals Monitoring",
        minimum_proficiency=2,
        is_mandatory=False,
    )
    shift = _make_shift(skill_requirements=[skill_req, opt_skill])
    cand = _make_candidate(
        shift=shift,
        skills_by_id={skill_req.skill_id: 4, opt_skill.skill_id: 3},
        verified_skills_by_id={skill_req.skill_id: True, opt_skill.skill_id: True},
        availability_windows=[
            {
                "id": uuid4(),
                "start_at": shift.start_at,
                "end_at": shift.end_at,
                "availability_status": "preferred",
            }
        ],
        client_continuity_visits={shift.client_id: 3},
    )

    res = DeterministicComplianceEngine().evaluate_candidate(shift=shift, candidate=cand)
    assert res.eligible is True
    assert all(r.outcome == "pass" for r in res.rule_checks)
    assert res.travel_km == 4
    assert res.preference_score == 100
    assert res.continuity_visits == 3
    assert res.skill_bonus == 3


def test_compliance_inactive_and_duplicate_assignment_reject() -> None:
    cg_id = uuid4()
    shift = _make_shift(active_assignment_caregiver_ids=frozenset({cg_id}))
    cand = _make_candidate(shift=shift, caregiver_id=cg_id, status="inactive")

    res = DeterministicComplianceEngine().evaluate_candidate(shift=shift, candidate=cand)
    assert res.eligible is False
    by_code = {r.rule_code: r.outcome for r in res.rule_checks}
    assert by_code["CAREGIVER_ACTIVE"] == "fail"
    assert by_code["NO_DUPLICATE_ACTIVE_ASSIGNMENT"] == "fail"


def test_compliance_missing_and_low_proficiency_skill_rejected() -> None:
    skill_id = uuid4()
    shift = _make_shift(
        skill_requirements=[
            SkillRequirementSpec(
                skill_id=skill_id,
                skill_code="ADL_SUPPORT",
                skill_name="ADL Support",
                minimum_proficiency=4,
                is_mandatory=True,
            )
        ]
    )
    missing_cand = _make_candidate(shift=shift, skills_by_id={})
    low_cand = _make_candidate(shift=shift, skills_by_id={skill_id: 2})

    engine = DeterministicComplianceEngine()
    assert engine.evaluate_candidate(shift=shift, candidate=missing_cand).eligible is False
    assert engine.evaluate_candidate(shift=shift, candidate=low_cand).eligible is False


def test_compliance_credential_unknown_pending_expired_and_revoked_never_pass() -> None:
    shift = _make_shift()
    engine = DeterministicComplianceEngine()

    # Missing credential record => fail-closed unknown
    missing = _make_candidate(shift=shift, credentials_by_type={"CPR_FIRST_AID": []})
    res_missing = engine.evaluate_candidate(shift=shift, candidate=missing)
    assert res_missing.eligible is False
    assert {r.rule_code: r.outcome for r in res_missing.rule_checks}[
        "REQUIRED_CREDENTIALS"
    ] == "unknown"

    # Pending verification => unknown
    pending = _make_candidate(
        shift=shift,
        credentials_by_type={
            **_valid_creds(shift.start_at, shift.end_at),
            "CPR_FIRST_AID": [
                {
                    "id": uuid4(),
                    "status": "pending_verification",
                    "issued_at": shift.start_at - timedelta(days=10),
                    "expires_at": shift.end_at + timedelta(days=90),
                    "invalidated_at": None,
                }
            ],
        },
    )
    res_pending = engine.evaluate_candidate(shift=shift, candidate=pending)
    assert res_pending.eligible is False
    assert {r.rule_code: r.outcome for r in res_pending.rule_checks}[
        "REQUIRED_CREDENTIALS"
    ] == "unknown"

    # Expires before shift ends => fail
    expired = _make_candidate(
        shift=shift,
        credentials_by_type={
            **_valid_creds(shift.start_at, shift.end_at),
            "CPR_FIRST_AID": [
                {
                    "id": uuid4(),
                    "status": "valid",
                    "issued_at": shift.start_at - timedelta(days=90),
                    "expires_at": shift.end_at - timedelta(minutes=1),
                    "invalidated_at": None,
                }
            ],
        },
    )
    assert engine.evaluate_candidate(shift=shift, candidate=expired).eligible is False

    # Soft invalidated => fail
    revoked = _make_candidate(
        shift=shift,
        credentials_by_type={
            **_valid_creds(shift.start_at, shift.end_at),
            "BACKGROUND_CHECK": [
                {
                    "id": uuid4(),
                    "status": "valid",
                    "issued_at": shift.start_at - timedelta(days=90),
                    "expires_at": shift.end_at + timedelta(days=90),
                    "invalidated_at": shift.start_at - timedelta(days=1),
                }
            ],
        },
    )
    assert engine.evaluate_candidate(shift=shift, candidate=revoked).eligible is False


def test_compliance_availability_split_gap_unavailable_and_tentative() -> None:
    shift = _make_shift()
    engine = DeterministicComplianceEngine()
    mid = shift.start_at + timedelta(hours=2)

    # No windows => unknown
    assert (
        engine.evaluate_candidate(
            shift=shift, candidate=_make_candidate(shift=shift, availability_windows=[])
        ).eligible
        is False
    )

    # Contiguous split windows pass
    split_ok = _make_candidate(
        shift=shift,
        availability_windows=[
            {
                "id": uuid4(),
                "start_at": shift.start_at,
                "end_at": mid,
                "availability_status": "available",
            },
            {
                "id": uuid4(),
                "start_at": mid,
                "end_at": shift.end_at,
                "availability_status": "preferred",
            },
        ],
    )
    assert engine.evaluate_candidate(shift=shift, candidate=split_ok).eligible is True

    # 15-minute gap inside shift fails
    gap_fail = _make_candidate(
        shift=shift,
        availability_windows=[
            {
                "id": uuid4(),
                "start_at": shift.start_at,
                "end_at": mid - timedelta(minutes=15),
                "availability_status": "available",
            },
            {
                "id": uuid4(),
                "start_at": mid,
                "end_at": shift.end_at,
                "availability_status": "available",
            },
        ],
    )
    assert engine.evaluate_candidate(shift=shift, candidate=gap_fail).eligible is False

    # Explicit unavailable block overrides available window
    unavail = _make_candidate(
        shift=shift,
        availability_windows=[
            {
                "id": uuid4(),
                "start_at": shift.start_at,
                "end_at": shift.end_at,
                "availability_status": "available",
            },
            {
                "id": uuid4(),
                "start_at": mid,
                "end_at": mid + timedelta(minutes=30),
                "availability_status": "unavailable",
            },
        ],
    )
    assert engine.evaluate_candidate(shift=shift, candidate=unavail).eligible is False

    # Tentative alone is insufficient
    tentative = _make_candidate(
        shift=shift,
        availability_windows=[
            {
                "id": uuid4(),
                "start_at": shift.start_at,
                "end_at": shift.end_at,
                "availability_status": "tentative",
            }
        ],
    )
    assert engine.evaluate_candidate(shift=shift, candidate=tentative).eligible is False


def test_compliance_overlap_weekly_hours_and_unknown_region() -> None:
    shift = _make_shift(duration_hours=4)
    engine = DeterministicComplianceEngine()

    # Adjacent completed assignment is valid; overlapping confirmed/completed rejects
    adjacent = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=shift.client_id,
        status="completed",
        start_at=shift.start_at - timedelta(hours=4),
        end_at=shift.start_at,
    )
    cancelled_overlap = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=shift.client_id,
        status="cancelled",
        start_at=shift.start_at,
        end_at=shift.end_at,
    )
    cand_ok = _make_candidate(
        shift=shift,
        max_weekly_minutes=480,
        existing_assignments=[adjacent, cancelled_overlap],
    )
    res_ok = engine.evaluate_candidate(shift=shift, candidate=cand_ok)
    assert res_ok.eligible is True
    assert res_ok.existing_week_minutes == 240
    assert res_ok.projected_week_minutes == 480

    # Overlapping completed assignment rejects
    overlapping_completed = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=shift.client_id,
        status="completed",
        start_at=shift.start_at + timedelta(hours=1),
        end_at=shift.end_at - timedelta(hours=1),
    )
    assert (
        engine.evaluate_candidate(
            shift=shift,
            candidate=_make_candidate(shift=shift, existing_assignments=[overlapping_completed]),
        ).eligible
        is False
    )

    # Weekly hour cap violation (already at 300, shift adds 240 > 480)
    prior_other_day = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=shift.client_id,
        status="confirmed",
        start_at=shift.start_at - timedelta(days=1),
        end_at=shift.start_at - timedelta(days=1) + timedelta(minutes=300),
    )
    assert (
        engine.evaluate_candidate(
            shift=shift,
            candidate=_make_candidate(
                shift=shift, max_weekly_minutes=480, existing_assignments=[prior_other_day]
            ),
        ).eligible
        is False
    )

    # Unknown region pair fails closed
    unknown_reg = engine.evaluate_candidate(
        shift=shift,
        candidate=_make_candidate(shift=shift, home_region="UnmappedIsland"),
    )
    assert unknown_reg.eligible is False
    assert {r.rule_code: r.outcome for r in unknown_reg.rule_checks}[
        "REGIONAL_REACHABILITY"
    ] == "unknown"


def test_cpsat_multi_staff_infeasible_batch_non_overlap_and_stress_benchmark() -> None:
    engine = DeterministicComplianceEngine()
    cpsat = CPSATScheduler()

    # 1) Multi-staff (2 caregivers required) + 1 ineligible caregiver never selected
    shift = _make_shift(required_staff_count=2)
    c1 = _make_candidate(shift=shift, code="CG-01", home_region="North")
    c2 = _make_candidate(shift=shift, code="CG-02", home_region="Central")
    c3_bad = _make_candidate(shift=shift, code="CG-03", status="inactive")
    comp = engine.evaluate_shift(shift=shift, candidates=[c1, c2, c3_bad])
    assert comp.eligible_count == 2
    plan = cpsat.solve(
        [
            SchedulingProblemInput(
                shift=shift,
                snapshots_by_caregiver={c.caregiver_id: c for c in [c1, c2, c3_bad]},
                compliance=comp,
            )
        ]
    )
    assert plan.solver_status == "optimal"
    assert plan.total_filled_slots == 2
    selected_ids = {
        a.caregiver_id for a in plan.shift_outcomes[shift.shift_id].selected_allocations
    }
    assert selected_ids == {c1.caregiver_id, c2.caregiver_id}

    # 2) Infeasible shift reports uncovered explanation and selects 0
    infeasible_comp = engine.evaluate_shift(shift=shift, candidates=[c3_bad])
    infeasible_plan = cpsat.solve(
        [
            SchedulingProblemInput(
                shift=shift,
                snapshots_by_caregiver={c3_bad.caregiver_id: c3_bad},
                compliance=infeasible_comp,
            )
        ]
    )
    assert infeasible_plan.solver_status == "infeasible"
    assert infeasible_plan.total_filled_slots == 0
    assert infeasible_plan.shift_outcomes[shift.shift_id].uncovered_explanation is not None

    # 3) Joint non-overlap and weekly cap across two shifts
    shared_id = uuid4()
    s_early_low = _make_shift(urgency="low", duration_hours=4)
    s_overlap_crit = _make_shift(
        agency_id=s_early_low.agency_id,
        start_at=s_early_low.start_at + timedelta(hours=1),
        duration_hours=4,
        urgency="critical",
    )
    snap_shared_low = _make_candidate(
        shift=s_early_low, caregiver_id=shared_id, max_weekly_minutes=480
    )
    snap_shared_crit = _make_candidate(
        shift=s_overlap_crit, caregiver_id=shared_id, max_weekly_minutes=480
    )
    joint_plan = cpsat.solve(
        [
            SchedulingProblemInput(
                shift=s_early_low,
                snapshots_by_caregiver={shared_id: snap_shared_low},
                compliance=engine.evaluate_shift(shift=s_early_low, candidates=[snap_shared_low]),
            ),
            SchedulingProblemInput(
                shift=s_overlap_crit,
                snapshots_by_caregiver={shared_id: snap_shared_crit},
                compliance=engine.evaluate_shift(
                    shift=s_overlap_crit, candidates=[snap_shared_crit]
                ),
            ),
        ]
    )
    # Only the critical shift can be covered because the caregiver cannot overlap
    assert joint_plan.total_filled_slots == 1
    assert joint_plan.shift_outcomes[s_overlap_crit.shift_id].filled_slots == 1
    assert joint_plan.shift_outcomes[s_early_low.shift_id].filled_slots == 0

    # 4) Contention stress test: OR-Tools strictly beats Greedy baseline
    stress = build_contention_stress_problems()
    stress_bench = run_paired_benchmark(
        problems=stress,
        dataset_name="contention_stress",
        profile="stress",
        weights=SolverWeights(),
    )
    assert stress_bench.greedy.compliance_violations == 0
    assert stress_bench.ortools_cpsat.compliance_violations == 0
    assert (
        stress_bench.ortools_cpsat.objective_breakdown.total_objective
        < stress_bench.greedy.objective_breakdown.total_objective
    )
    assert stress_bench.ortools_cpsat.slot_fill_rate > stress_bench.greedy.slot_fill_rate


def test_synthetic_profile_benchmarks_reproducible_and_valid() -> None:
    b1 = benchmark_synthetic_profile(profile="small", seed=42)
    b2 = benchmark_synthetic_profile(profile="small", seed=42)

    assert b1.dataset_checksum == b2.dataset_checksum
    assert b1.greedy.filled_slots == b2.greedy.filled_slots
    assert b1.ortools_cpsat.filled_slots == b2.ortools_cpsat.filled_slots
    assert b1.ortools_cpsat.compliance_violations == 0
    assert b1.greedy.compliance_violations == 0
    assert b1.ortools_cpsat.retrieval_recall == 1.0
    assert (
        b1.ortools_cpsat.objective_breakdown.total_objective
        <= b1.greedy.objective_breakdown.total_objective
    )


def test_openapi_includes_milestone_3_routes() -> None:
    app = create_app(
        Settings(
            app_env="test",
            auth_secret_key=SecretStr("unit-test-only-auth-secret-key-32ch"),
        )
    )
    paths = set(app.openapi()["paths"].keys())
    expected = {
        "/api/v1/shifts/{shift_id}/candidates",
        "/api/v1/shifts/{shift_id}/credential-requirements",
        "/api/v1/shifts/{shift_id}/recommendations",
        "/api/v1/scheduling/optimize-batch",
        "/api/v1/scheduling/benchmark",
    }
    assert expected <= paths


def test_p1_weekly_boundary_interval_splitting_dst_and_near_cap() -> None:
    engine = DeterministicComplianceEngine()
    tz_ny = "America/New_York"

    # 1) Sunday-to-Monday crossing: 2026-12-20 22:00 EST -> 2026-12-21 02:00 EST
    # (03:00 UTC Mon -> 07:00 UTC Mon; Mon 00:00 EST == 05:00 UTC Mon)
    cross_start = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)
    cross_end = datetime(2026, 12, 21, 7, 0, tzinfo=UTC)
    slices = split_interval_by_agency_weeks(
        start_at=cross_start, end_at=cross_end, agency_timezone=tz_ny
    )
    assert len(slices) == 2
    assert [s.minutes for s in slices] == [120, 120]

    # 2) Shift crossing multiple weekly boundaries (170 hours -> spans 3 calendar weeks)
    long_slices = split_interval_by_agency_weeks(
        start_at=datetime(2026, 12, 21, 3, 0, tzinfo=UTC),
        end_at=datetime(2026, 12, 28, 8, 0, tzinfo=UTC),
        agency_timezone=tz_ny,
    )
    assert len(long_slices) == 3
    span_delta = (
        datetime(2026, 12, 28, 8, 0, tzinfo=UTC) - datetime(2026, 12, 21, 3, 0, tzinfo=UTC)
    ).total_seconds()
    assert sum(s.minutes for s in long_slices) == int(span_delta // 60)

    # 3) Existing assignment crossing a week boundary + caregiver near cap in week 1
    existing_cross = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=None,
        status="completed",
        # 2026-12-13 23:00 EST (Dec 14 04:00 UTC) -> Dec 14 03:00 EST (Dec 14 08:00 UTC)
        # Week A gets 60 min (Dec 13 23:00-24:00 EST), Week B gets 180 min
        start_at=datetime(2026, 12, 14, 4, 0, tzinfo=UTC),
        end_at=datetime(2026, 12, 14, 8, 0, tzinfo=UTC),
        service_region="North",
    )
    ex_map = compute_existing_minutes_by_week(
        spans=[(existing_cross.start_at, existing_cross.end_at, "completed")],
        agency_timezone=tz_ny,
    )
    assert sorted(ex_map.values()) == [60, 180]

    # Target shift: Sun Dec 20 22:00 EST -> Mon Dec 21 02:00 EST (120m Week B, 120m Week C)
    # Earlier in Week B caregiver already has 2220 min + 180m from existing_cross = 2400 total;
    # Wait: give them 2280 total in Week B so +120 passes (2400) while 2300 total fails (2420)!
    shift_cross = _make_shift(
        start_at=cross_start,
        duration_hours=4,
        agency_timezone=tz_ny,
        agency_settings={"soft_overtime_threshold_minutes": 200},
    )
    prior_week_b = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=shift_cross.client_id,
        status="confirmed",
        start_at=datetime(2026, 12, 18, 13, 0, tzinfo=UTC),
        end_at=datetime(2026, 12, 18, 17, 0, tzinfo=UTC),
        service_region="North",
    )
    # 180 (existing_cross in W_B) + 240 (prior_week_b) = 420 existing in W_B, 0 in W_C.
    # With cap=540: W_B projected = 420+120 = 540 <= 540 (PASS!), W_C projected = 120 <= 540
    cg_fit = _make_candidate(
        shift=shift_cross,
        max_weekly_minutes=540,
        existing_assignments=[existing_cross, prior_week_b],
    )
    res_fit = engine.evaluate_candidate(shift=shift_cross, candidate=cg_fit)
    assert res_fit.eligible is True
    assert len(res_fit.weekly_slices) == 2
    assert res_fit.projected_week_minutes == 540

    # Drop cap to 530 => Week B projected 540 > 530 => FAIL
    cg_over = _make_candidate(
        shift=shift_cross,
        max_weekly_minutes=530,
        existing_assignments=[existing_cross, prior_week_b],
    )
    assert engine.evaluate_candidate(shift=shift_cross, candidate=cg_over).eligible is False

    # 4) Opposite sides of week boundary (Sun 18-22 EST & Mon 06-10 EST) budget independently
    s_sun = _make_shift(
        agency_id=shift_cross.agency_id,
        start_at=datetime(2026, 12, 20, 23, 0, tzinfo=UTC),
        duration_hours=4,
        agency_timezone=tz_ny,
    )
    s_mon = _make_shift(
        agency_id=shift_cross.agency_id,
        start_at=datetime(2026, 12, 21, 11, 0, tzinfo=UTC),
        duration_hours=4,
        agency_timezone=tz_ny,
    )
    shared_id = uuid4()
    snap_sun = _make_candidate(
        shift=s_sun,
        caregiver_id=shared_id,
        max_weekly_minutes=240,
        availability_windows=[
            {
                "id": uuid4(),
                "start_at": s_sun.start_at - timedelta(hours=1),
                "end_at": s_mon.end_at + timedelta(hours=1),
                "availability_status": "available",
            }
        ],
    )
    snap_mon = _make_candidate(
        shift=s_mon,
        caregiver_id=shared_id,
        max_weekly_minutes=240,
        availability_windows=snap_sun.availability_windows,
    )
    probs = [
        SchedulingProblemInput(
            shift=s_sun,
            snapshots_by_caregiver={shared_id: snap_sun},
            compliance=engine.evaluate_shift(shift=s_sun, candidates=[snap_sun]),
        ),
        SchedulingProblemInput(
            shift=s_mon,
            snapshots_by_caregiver={shared_id: snap_mon},
            compliance=engine.evaluate_shift(shift=s_mon, candidates=[snap_mon]),
        ),
    ]
    for solver in (CPSATScheduler(), GreedyScheduler()):
        plan = solver.solve(probs)
        assert plan.total_filled_slots == 2
        metrics = evaluate_plan_metrics(plan=plan, problems=probs, retrieval_recall=1.0)
        assert metrics.compliance_violations == 0

    # 5) DST Spring-forward (2026-03-08 America/New_York: 01:00 EST -> 04:00 EDT = 120 real min)
    spring_slices = split_interval_by_agency_weeks(
        start_at=datetime(2026, 3, 8, 6, 0, tzinfo=UTC),  # 01:00 EST
        end_at=datetime(2026, 3, 8, 8, 0, tzinfo=UTC),  # 04:00 EDT
        agency_timezone=tz_ny,
    )
    assert len(spring_slices) == 1
    assert spring_slices[0].minutes == 120

    # 6) DST Fall-back (2026-11-01 America/New_York: 00:00 EDT -> 03:00 EST = 240 real min)
    fall_slices = split_interval_by_agency_weeks(
        start_at=datetime(2026, 11, 1, 4, 0, tzinfo=UTC),  # 00:00 EDT
        end_at=datetime(2026, 11, 1, 8, 0, tzinfo=UTC),  # 03:00 EST
        agency_timezone=tz_ny,
    )
    assert len(fall_slices) == 1
    assert fall_slices[0].minutes == 240


def test_p2_solver_termination_status_separation() -> None:
    engine = DeterministicComplianceEngine()
    s1 = _make_shift(required_staff_count=1)
    c1 = _make_candidate(shift=s1, code="CG-T1")
    prob_ok = SchedulingProblemInput(
        shift=s1,
        snapshots_by_caregiver={c1.caregiver_id: c1},
        compliance=engine.evaluate_shift(shift=s1, candidates=[c1]),
    )

    # 1) OPTIMAL full coverage
    opt_plan = CPSATScheduler().solve([prob_ok])
    assert opt_plan.solver_termination_status == "OPTIMAL"
    assert opt_plan.coverage_outcome == "full"
    assert opt_plan.solver_status == "optimal"

    # 2) Forced short timeout -> UNKNOWN does NOT claim infeasibility
    unknown_plan = CPSATScheduler(solve_fn=lambda _m, _t: (int(cp_model.UNKNOWN), None)).solve(
        [prob_ok]
    )
    assert unknown_plan.solver_termination_status == "UNKNOWN"
    assert unknown_plan.coverage_outcome == "uncovered"
    assert unknown_plan.solver_status == "unknown"
    out_unknown = unknown_plan.shift_outcomes[s1.shift_id]
    assert out_unknown.status == "uncovered"
    assert "not proven" in (out_unknown.uncovered_explanation or "").lower()

    # Verify real tiny CP-SAT timeout completes cleanly with valid termination enum
    tiny_timeout_plan = CPSATScheduler(weights=SolverWeights(max_time_seconds=1e-9)).solve(
        [prob_ok]
    )
    assert tiny_timeout_plan.solver_termination_status in ("OPTIMAL", "FEASIBLE", "UNKNOWN")

    # 3) Proven FEASIBLE incumbent with partial coverage retains FEASIBLE termination status
    s2 = _make_shift(agency_id=s1.agency_id, start_at=s1.start_at + timedelta(hours=6))
    c_bad = _make_candidate(shift=s2, code="CG-BAD", status="inactive")
    prob_empty = SchedulingProblemInput(
        shift=s2,
        snapshots_by_caregiver={c_bad.caregiver_id: c_bad},
        compliance=engine.evaluate_shift(shift=s2, candidates=[c_bad]),
    )

    def _feasible_incumbent_hook(model: cp_model.CpModel, max_t: float):  # type: ignore[no-untyped-def]
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = max_t
        solver.solve(model)
        return int(cp_model.FEASIBLE), solver

    feasible_partial = CPSATScheduler(solve_fn=_feasible_incumbent_hook).solve(
        [prob_ok, prob_empty]
    )
    assert feasible_partial.solver_termination_status == "FEASIBLE"
    assert feasible_partial.coverage_outcome == "partial"
    assert feasible_partial.total_filled_slots == 1

    # 4) Proven INFEASIBLE termination
    inf_plan = CPSATScheduler(solve_fn=lambda _m, _t: (int(cp_model.INFEASIBLE), None)).solve(
        [prob_ok]
    )
    assert inf_plan.solver_termination_status == "INFEASIBLE"
    assert inf_plan.coverage_outcome == "uncovered"
    assert inf_plan.solver_status == "infeasible"

    # 5) MODEL_INVALID handling (invalid bounds/raw status) -> never claims infeasible
    invalid_plan = CPSATScheduler(weights=SolverWeights(max_time_seconds=0.0)).solve([prob_ok])
    assert invalid_plan.solver_termination_status == "MODEL_INVALID"
    assert invalid_plan.coverage_outcome == "uncovered"
    assert invalid_plan.solver_status == "model_invalid"


def test_p3_sequential_travel_feasibility_and_directional_rules() -> None:
    engine = DeterministicComplianceEngine()
    dir_settings = {
        "region_distances": {
            "North->South": {"distance_km": 22, "travel_minutes": 60},
            "South->North": {"distance_km": 22, "travel_minutes": 15},
        },
        "directional_travel_only": True,
    }
    base_start = datetime(2026, 12, 16, 14, 0, tzinfo=UTC)

    # 1) Back-to-back insufficient vs sufficient transfer from existing prior assignment
    shift_south = _make_shift(
        start_at=base_start,
        duration_hours=3,
        service_region="South",
        agency_settings=dir_settings,
    )
    prior_north_tight = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=uuid4(),
        status="confirmed",
        start_at=base_start - timedelta(hours=3, minutes=30),
        end_at=base_start - timedelta(minutes=30),  # 30 min gap < 60 min North->South!
        service_region="North",
    )
    cg_tight = _make_candidate(
        shift=shift_south, home_region="South", existing_assignments=[prior_north_tight]
    )
    res_tight = engine.evaluate_candidate(shift=shift_south, candidate=cg_tight)
    assert res_tight.eligible is False
    assert {r.rule_code: r.outcome for r in res_tight.rule_checks}[
        "SEQUENTIAL_TRAVEL_FEASIBILITY"
    ] == "fail"

    # Opposite direction (South prior -> North target) only needs 15 min => 30 min gap PASSES!
    shift_north = _make_shift(
        start_at=base_start,
        duration_hours=3,
        service_region="North",
        agency_settings=dir_settings,
    )
    prior_south = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=uuid4(),
        status="completed",
        start_at=base_start - timedelta(hours=3, minutes=30),
        end_at=base_start - timedelta(minutes=30),
        service_region="South",
    )
    cg_ok_dir = _make_candidate(
        shift=shift_north, home_region="North", existing_assignments=[prior_south]
    )
    assert engine.evaluate_candidate(shift=shift_north, candidate=cg_ok_dir).eligible is True

    # 2) Target shift -> existing future assignment (10 min gap < 15 min South->North) fails
    future_north_tight = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=uuid4(),
        status="confirmed",
        start_at=shift_south.end_at + timedelta(minutes=10),
        end_at=shift_south.end_at + timedelta(hours=3),
        service_region="North",
    )
    cg_future_fail = _make_candidate(
        shift=shift_south, home_region="South", existing_assignments=[future_north_tight]
    )
    assert engine.evaluate_candidate(shift=shift_south, candidate=cg_future_fail).eligible is False

    # 3) Unknown regional transfer between existing assignment and target -> fail-closed unknown
    prior_unknown = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=uuid4(),
        status="confirmed",
        start_at=base_start - timedelta(hours=4),
        end_at=base_start - timedelta(hours=1),
        service_region="UnmappedIsland",
    )
    cg_unknown = _make_candidate(
        shift=shift_north, home_region="North", existing_assignments=[prior_unknown]
    )
    res_unknown = engine.evaluate_candidate(shift=shift_north, candidate=cg_unknown)
    assert res_unknown.eligible is False
    assert {r.rule_code: r.outcome for r in res_unknown.rule_checks}[
        "SEQUENTIAL_TRAVEL_FEASIBILITY"
    ] == "unknown"

    # 4) Two batch shifts in different regions (North then East, 10 min gap < 24 min travel):
    # Shared caregiver may take ONLY ONE shift in BOTH CP-SAT and Greedy!
    s_b1 = _make_shift(start_at=base_start, duration_hours=3, service_region="North")
    s_b2 = _make_shift(
        agency_id=s_b1.agency_id,
        start_at=s_b1.end_at + timedelta(minutes=10),
        duration_hours=3,
        service_region="East",
    )
    shared_id = uuid4()
    avail_all = [
        {
            "id": uuid4(),
            "start_at": s_b1.start_at - timedelta(hours=1),
            "end_at": s_b2.end_at + timedelta(hours=1),
            "availability_status": "available",
        }
    ]
    c_b1 = _make_candidate(
        shift=s_b1, caregiver_id=shared_id, home_region="North", availability_windows=avail_all
    )
    c_b2 = _make_candidate(
        shift=s_b2, caregiver_id=shared_id, home_region="North", availability_windows=avail_all
    )
    batch_probs = [
        SchedulingProblemInput(
            shift=s_b1,
            snapshots_by_caregiver={shared_id: c_b1},
            compliance=engine.evaluate_shift(shift=s_b1, candidates=[c_b1]),
        ),
        SchedulingProblemInput(
            shift=s_b2,
            snapshots_by_caregiver={shared_id: c_b2},
            compliance=engine.evaluate_shift(shift=s_b2, candidates=[c_b2]),
        ),
    ]
    for solver in (CPSATScheduler(), GreedyScheduler()):
        plan = solver.solve(batch_probs)
        assert plan.total_filled_slots == 1
        metrics = evaluate_plan_metrics(plan=plan, problems=batch_probs, retrieval_recall=1.0)
        assert metrics.compliance_violations == 0


def test_p2_empty_eligible_recall_null_and_50_seed_evaluation_suite() -> None:
    engine = DeterministicComplianceEngine()
    s_empty = _make_shift()
    c_inactive = _make_candidate(shift=s_empty, status="inactive")
    prob = SchedulingProblemInput(
        shift=s_empty,
        snapshots_by_caregiver={c_inactive.caregiver_id: c_inactive},
        compliance=engine.evaluate_shift(shift=s_empty, candidates=[c_inactive]),
    )
    plan = CPSATScheduler().solve([prob])
    metrics_null_recall = evaluate_plan_metrics(plan=plan, problems=[prob], retrieval_recall=None)
    assert metrics_null_recall.retrieval_recall is None

    # 50-seed multi-scenario reproducible suite
    suite_a = run_multi_seed_evaluation_suite(num_seeds=50, base_seed=1)
    suite_b = run_multi_seed_evaluation_suite(num_seeds=50, base_seed=1)
    assert suite_a.report_checksum == suite_b.report_checksum
    assert suite_a.num_seeds == 50
    assert len(suite_a.by_scenario) == 8
    assert suite_a.overall_greedy.total_compliance_violations == 0
    assert suite_a.overall_cpsat.total_compliance_violations == 0
    assert suite_a.cpsat_win_count > suite_a.greedy_win_count
    assert suite_a.overall_cpsat.mean_total_objective < suite_a.overall_greedy.mean_total_objective
    assert suite_a.overall_cpsat.mean_fill_rate >= suite_a.overall_greedy.mean_fill_rate


def test_m32_consecutive_selected_arc_chain_and_reversed_direction() -> None:
    engine = DeterministicComplianceEngine()
    base = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
    chain_settings: dict[str, object] = {
        "region_distances": {
            "HubB->HubA": {"distance_km": 6, "travel_minutes": 15},
            "HubB->HubB": {"distance_km": 2, "travel_minutes": 5},
            "HubB->HubC": {"distance_km": 8, "travel_minutes": 20},
            "HubA->HubB": {"distance_km": 6, "travel_minutes": 15},
            "HubC->HubB": {"distance_km": 8, "travel_minutes": 45},
            # HubA->HubC intentionally omitted => direct A->C is unknown (fail-closed)
        },
        "directional_travel_only": True,
        "fail_closed_unknown_travel": True,
    }
    agency_id = uuid4()
    s_a = _make_shift(
        agency_id=agency_id,
        start_at=base,
        duration_hours=2,
        service_region="HubA",
        agency_settings=chain_settings,
    )
    s_b = _make_shift(
        agency_id=agency_id,
        start_at=base + timedelta(hours=2, minutes=30),
        duration_hours=2,
        service_region="HubB",
        agency_settings=chain_settings,
    )
    s_c = _make_shift(
        agency_id=agency_id,
        start_at=base + timedelta(hours=5),
        duration_hours=2,
        service_region="HubC",
        agency_settings=chain_settings,
    )
    cg_id = uuid4()
    avail_all = [
        {
            "id": uuid4(),
            "start_at": base - timedelta(hours=1),
            "end_at": base + timedelta(hours=10),
            "availability_status": "available",
        }
    ]
    c_a = _make_candidate(
        shift=s_a, caregiver_id=cg_id, home_region="HubB", availability_windows=avail_all
    )
    c_b = _make_candidate(
        shift=s_b, caregiver_id=cg_id, home_region="HubB", availability_windows=avail_all
    )
    c_c = _make_candidate(
        shift=s_c, caregiver_id=cg_id, home_region="HubB", availability_windows=avail_all
    )

    p_a = SchedulingProblemInput(
        shift=s_a,
        snapshots_by_caregiver={cg_id: c_a},
        compliance=engine.evaluate_shift(shift=s_a, candidates=[c_a]),
    )
    p_b = SchedulingProblemInput(
        shift=s_b,
        snapshots_by_caregiver={cg_id: c_b},
        compliance=engine.evaluate_shift(shift=s_b, candidates=[c_b]),
    )
    p_c = SchedulingProblemInput(
        shift=s_c,
        snapshots_by_caregiver={cg_id: c_c},
        compliance=engine.evaluate_shift(shift=s_c, candidates=[c_c]),
    )

    # 1) A->B->C succeeds for both CP-SAT & Greedy even though direct A->C is unknown
    for solver in (CPSATScheduler(), GreedyScheduler()):
        plan = solver.solve([p_a, p_b, p_c])
        assert plan.total_filled_slots == 3
        metrics = evaluate_plan_metrics(plan=plan, problems=[p_a, p_b, p_c], retrieval_recall=1.0)
        assert metrics.compliance_violations == 0

    # 2) Without intervening B, direct A->C is unknown/impossible -> max 1 shift selected
    for solver in (CPSATScheduler(), GreedyScheduler()):
        plan_ac = solver.solve([p_a, p_c])
        assert plan_ac.total_filled_slots == 1
        assert (
            evaluate_plan_metrics(
                plan=plan_ac, problems=[p_a, p_c], retrieval_recall=1.0
            ).compliance_violations
            == 0
        )

    # 3) Multi-stop stress scenario passes cleanly under benchmark evaluation
    stress_chain = build_multi_stop_travel_stress_problems()
    chain_bench = run_paired_benchmark(
        problems=stress_chain,
        dataset_name="multi-stop-chain",
        profile="multi_stop_stress",
    )
    assert chain_bench.ortools_cpsat.slot_fill_rate == 1.0
    assert chain_bench.ortools_cpsat.compliance_violations == 0
    assert chain_bench.greedy.compliance_violations == 0

    # 4) Reversed direction: C -> B (45 min) with 30 min gap fails, whereas B -> C (20 min) passed
    s_c_early = _make_shift(
        agency_id=agency_id,
        start_at=base,
        duration_hours=2,
        service_region="HubC",
        agency_settings=chain_settings,
    )
    s_b_next = _make_shift(
        agency_id=agency_id,
        start_at=base + timedelta(hours=2, minutes=30),
        duration_hours=2,
        service_region="HubB",
        agency_settings=chain_settings,
    )
    c_ce = _make_candidate(
        shift=s_c_early, caregiver_id=cg_id, home_region="HubB", availability_windows=avail_all
    )
    c_bn = _make_candidate(
        shift=s_b_next, caregiver_id=cg_id, home_region="HubB", availability_windows=avail_all
    )
    rev_probs = [
        SchedulingProblemInput(
            shift=s_c_early,
            snapshots_by_caregiver={cg_id: c_ce},
            compliance=engine.evaluate_shift(shift=s_c_early, candidates=[c_ce]),
        ),
        SchedulingProblemInput(
            shift=s_b_next,
            snapshots_by_caregiver={cg_id: c_bn},
            compliance=engine.evaluate_shift(shift=s_b_next, candidates=[c_bn]),
        ),
    ]
    for solver in (CPSATScheduler(), GreedyScheduler()):
        rev_plan = solver.solve(rev_probs)
        assert rev_plan.total_filled_slots == 1


def test_m32_lexicographic_two_pass_and_pass2_timeout() -> None:
    engine = DeterministicComplianceEngine()
    base = datetime(2026, 12, 23, 13, 0, tzinfo=UTC)
    agency_id = uuid4()

    # Large synthetic scenario: 8 shifts competing across 4 caregivers; extreme soft weights
    # (continuity_weight = 10_000_000, preference_weight = 10_000_000, uncovered_weight = 1)
    # must NEVER sacrifice Pass 1 urgency-weighted coverage for soft rewards!
    extreme_weights = SolverWeights(
        uncovered_weight=1,
        travel_weight=100,
        continuity_weight=10_000_000,
        preference_weight=10_000_000,
        skill_weight=10_000_000,
        max_time_seconds=5.0,
    )
    cgs = []
    avail = [
        {
            "id": uuid4(),
            "start_at": base - timedelta(hours=1),
            "end_at": base + timedelta(hours=36),
            "availability_status": "preferred",
        }
    ]
    dummy_s = _make_shift(agency_id=agency_id, start_at=base, duration_hours=4)
    for idx in range(4):
        cgs.append(
            _make_candidate(
                shift=dummy_s,
                code=f"CG-LEX-{idx}",
                home_region="North",
                availability_windows=avail,
                client_continuity_visits={dummy_s.client_id: 5 if idx == 0 else 0},
            )
        )

    probs: list[SchedulingProblemInput] = []
    for idx in range(8):
        # First 4 overlap cleanly at `base` (need all 4 caregivers), next 4 at `base + 6h`
        start = base if idx < 4 else base + timedelta(hours=6)
        sh = _make_shift(
            agency_id=agency_id,
            client_id=dummy_s.client_id,
            start_at=start,
            duration_hours=4,
            urgency="critical" if idx < 4 else "high",
        )
        sh_cgs = [
            _make_candidate(
                shift=sh,
                caregiver_id=c.caregiver_id,
                code=c.synthetic_code,
                home_region="North",
                availability_windows=avail,
                client_continuity_visits=c.client_continuity_visits,
            )
            for c in cgs
        ]
        probs.append(
            SchedulingProblemInput(
                shift=sh,
                snapshots_by_caregiver={c.caregiver_id: c for c in sh_cgs},
                compliance=engine.evaluate_shift(shift=sh, candidates=sh_cgs),
            )
        )

    lex_plan = CPSATScheduler(weights=extreme_weights).solve(probs)
    assert lex_plan.total_filled_slots == 8
    assert lex_plan.coverage_outcome == "full"
    assert lex_plan.solver_termination_status == "OPTIMAL"
    assert lex_plan.pass1_termination_status == "OPTIMAL"
    assert lex_plan.pass2_termination_status == "OPTIMAL"

    # If Pass 2 times out with UNKNOWN after Pass 1 succeeded, coverage is still retained
    # and plan reports FEASIBLE (never UNKNOWN / INFEASIBLE!).
    timeout_pass2_plan = CPSATScheduler(
        pass2_solve_fn=lambda _m, _t: (int(cp_model.UNKNOWN), None)
    ).solve(probs)
    assert timeout_pass2_plan.total_filled_slots == 8
    assert timeout_pass2_plan.coverage_outcome == "full"
    assert timeout_pass2_plan.solver_termination_status == "FEASIBLE"
    assert timeout_pass2_plan.pass1_termination_status == "OPTIMAL"
    assert timeout_pass2_plan.pass2_termination_status == "UNKNOWN"


def test_m321_bridged_existing_plus_proposed_sequential_chain() -> None:
    """Milestone 3.2.1 regression suite covering all 10 assertions + intermediate fixed chain."""
    engine = DeterministicComplianceEngine()
    agency_id = uuid4()
    anchor = datetime(2026, 12, 24, 13, 0, tzinfo=UTC)  # 08:00 EST Thursday
    # Directional map: A->B, B->C, C->D are feasible (20 min vs 45-60 min gap);
    # A->C, B->D, and reverse edges are intentionally omitted (unknown -> fail closed).
    settings: dict[str, object] = {
        "max_travel_km": 40,
        "min_transfer_buffer_minutes": 10,
        "fail_closed_unknown_travel": True,
        "region_distances": {
            "HomeHub->ZoneA": {"distance_km": 10, "travel_minutes": 15},
            "HomeHub->ZoneB": {"distance_km": 10, "travel_minutes": 15},
            "HomeHub->ZoneC": {"distance_km": 10, "travel_minutes": 15},
            "HomeHub->ZoneD": {"distance_km": 10, "travel_minutes": 15},
            "ZoneA->ZoneB": {"distance_km": 6, "travel_minutes": 15},
            "ZoneB->ZoneC": {"distance_km": 7, "travel_minutes": 15},
            "ZoneC->ZoneD": {"distance_km": 6, "travel_minutes": 15},
            "ZoneB->ZoneA": {"distance_km": 9, "travel_minutes": 90},  # impossible reverse
        },
    }

    span_a = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=uuid4(),
        start_at=anchor,
        end_at=anchor + timedelta(hours=1),  # 08:00-09:00
        status="confirmed",
        service_region="ZoneA",
    )
    span_d = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=uuid4(),
        start_at=anchor + timedelta(hours=6),  # 14:00-15:00
        end_at=anchor + timedelta(hours=7),
        status="confirmed",
        service_region="ZoneD",
    )
    shift_b = _make_shift(
        agency_id=agency_id,
        start_at=anchor + timedelta(hours=2),  # 10:00-11:00 (gap A->B = 60m)
        duration_hours=1,
        service_region="ZoneB",
        agency_settings=settings,
    )
    shift_c = _make_shift(
        agency_id=agency_id,
        start_at=anchor + timedelta(hours=4),  # 12:00-13:00 (gap B->C = 60m, C->D = 60m)
        duration_hours=1,
        service_region="ZoneC",
        agency_settings=settings,
    )

    cg_id = uuid4()
    full_avail = [
        {
            "id": uuid4(),
            "start_at": anchor - timedelta(hours=1),
            "end_at": anchor + timedelta(hours=10),
            "availability_status": "available",
        }
    ]
    # Duplicate span_a across existing_assignments and adjacent_assignments to verify dedup.
    cand_b = _make_candidate(
        shift=shift_b,
        caregiver_id=cg_id,
        code="CG-CHAIN",
        home_region="HomeHub",
        availability_windows=full_avail,
        existing_assignments=[span_a, span_d],
        adjacent_assignments=[span_a],
    )
    cand_c = _make_candidate(
        shift=shift_c,
        caregiver_id=cg_id,
        code="CG-CHAIN",
        home_region="HomeHub",
        availability_windows=full_avail,
        existing_assignments=[span_a, span_d],
        adjacent_assignments=[span_d],
    )

    # (9) Single-shift compliance (batch_mode=False) still checks direct neighbors strictly.
    single_b = engine.evaluate_shift(shift=shift_b, candidates=[cand_b], batch_mode=False)
    single_c = engine.evaluate_shift(shift=shift_c, candidates=[cand_c], batch_mode=False)
    assert single_b.candidates[0].eligible is False
    assert single_c.candidates[0].eligible is False
    assert any(
        c.rule_code == "SEQUENTIAL_TRAVEL_FEASIBILITY" and c.outcome in ("fail", "unknown")
        for c in single_b.candidates[0].rule_checks
    )
    assert any(
        c.rule_code == "SEQUENTIAL_TRAVEL_FEASIBILITY" and c.outcome in ("fail", "unknown")
        for c in single_c.candidates[0].rule_checks
    )

    # Batch compliance defers sequential travel to joint solver validation.
    batch_prob_b = SchedulingProblemInput(
        shift=shift_b,
        snapshots_by_caregiver={cg_id: cand_b},
        compliance=engine.evaluate_shift(shift=shift_b, candidates=[cand_b], batch_mode=True),
    )
    batch_prob_c = SchedulingProblemInput(
        shift=shift_c,
        snapshots_by_caregiver={cg_id: cand_c},
        compliance=engine.evaluate_shift(shift=shift_c, candidates=[cand_c], batch_mode=True),
    )

    # (1) & (2) Joint CP-SAT selects BOTH B and C yielding valid A->B->C->D with 0 violations.
    joint_plan = CPSATScheduler().solve([batch_prob_b, batch_prob_c])
    assert joint_plan.total_filled_slots == 2
    assert joint_plan.solver_termination_status in ("OPTIMAL", "FEASIBLE")
    fixed_nodes = collect_caregiver_fixed_nodes(
        snapshots=[cand_b, cand_c],
        default_agency_settings=dict(settings),
    )
    assert len(fixed_nodes) == 2
    assert (
        count_merged_sequence_violations(
            fixed_nodes=fixed_nodes,
            selected_shifts=[shift_b, shift_c],
        )
        == 0
    )
    joint_metrics = evaluate_plan_metrics(
        plan=joint_plan,
        problems=[batch_prob_b, batch_prob_c],
        retrieval_recall=1.0,
    )
    assert joint_metrics.compliance_violations == 0

    # Greedy remains conservative without invalid selections (0 violations across merged sequence).
    greedy_joint = GreedyScheduler().solve([batch_prob_b, batch_prob_c])
    greedy_metrics = evaluate_plan_metrics(
        plan=greedy_joint,
        problems=[batch_prob_b, batch_prob_c],
        retrieval_recall=1.0,
    )
    assert greedy_metrics.compliance_violations == 0

    # (3) B alone is rejected (direct B->D is unknown/infeasible).
    for solver in (CPSATScheduler(), GreedyScheduler()):
        b_only = solver.solve([batch_prob_b])
        assert b_only.total_filled_slots == 0

    # (4) C alone is rejected (direct A->C is unknown/infeasible).
    for solver in (CPSATScheduler(), GreedyScheduler()):
        c_only = solver.solve([batch_prob_c])
        assert c_only.total_filled_slots == 0

    # (5) & (8) Removing ZoneB->ZoneC (making B->C unknown, fail-closed) rejects filling both.
    broken_settings = {
        **settings,
        "region_distances": {
            k: v
            for k, v in dict(settings["region_distances"]).items()
            if k != "ZoneB->ZoneC"  # type: ignore[arg-type]
        },
    }
    shift_b_brk = replace(shift_b, agency_settings=broken_settings)
    shift_c_brk = replace(shift_c, agency_settings=broken_settings)
    prob_b_brk = SchedulingProblemInput(
        shift=shift_b_brk,
        snapshots_by_caregiver={cg_id: cand_b},
        compliance=engine.evaluate_shift(shift=shift_b_brk, candidates=[cand_b], batch_mode=True),
    )
    prob_c_brk = SchedulingProblemInput(
        shift=shift_c_brk,
        snapshots_by_caregiver={cg_id: cand_c},
        compliance=engine.evaluate_shift(shift=shift_c_brk, candidates=[cand_c], batch_mode=True),
    )
    brk_plan = CPSATScheduler().solve([prob_b_brk, prob_c_brk])
    assert brk_plan.total_filled_slots == 0

    # (6) Direction reversal (ZoneC first -> ZoneB second, without ZoneC->ZoneB mapping) rejected.
    shift_c_early = replace(
        shift_c,
        shift_id=uuid4(),
        start_at=shift_b.start_at,
        end_at=shift_b.end_at,
    )
    shift_b_late = replace(
        shift_b,
        shift_id=uuid4(),
        start_at=shift_c.start_at,
        end_at=shift_c.end_at,
    )
    rev_plan = CPSATScheduler().solve(
        [
            SchedulingProblemInput(
                shift=shift_c_early,
                snapshots_by_caregiver={cg_id: cand_b},
                compliance=engine.evaluate_shift(
                    shift=shift_c_early, candidates=[cand_b], batch_mode=True
                ),
            ),
            SchedulingProblemInput(
                shift=shift_b_late,
                snapshots_by_caregiver={cg_id: cand_c},
                compliance=engine.evaluate_shift(
                    shift=shift_b_late, candidates=[cand_c], batch_mode=True
                ),
            ),
        ]
    )
    assert rev_plan.total_filled_slots == 0

    # (7a) Overlap against existing assignment remains rejected in batch_mode=True.
    shift_b_overlap = replace(shift_b, start_at=span_a.start_at + timedelta(minutes=30))
    assert (
        engine.evaluate_shift(shift=shift_b_overlap, candidates=[cand_b], batch_mode=True)
        .candidates[0]
        .eligible
        is False
    )

    # (7b) Weekly-hour cap remains enforced across existing (120m) + batch shifts.
    cand_b_cap = replace(cand_b, max_weekly_minutes=180)
    cand_c_cap = replace(cand_c, max_weekly_minutes=180)
    cap_plan = CPSATScheduler().solve(
        [
            SchedulingProblemInput(
                shift=shift_b,
                snapshots_by_caregiver={cg_id: cand_b_cap},
                compliance=engine.evaluate_shift(
                    shift=shift_b, candidates=[cand_b_cap], batch_mode=True
                ),
            ),
            SchedulingProblemInput(
                shift=shift_c,
                snapshots_by_caregiver={cg_id: cand_c_cap},
                compliance=engine.evaluate_shift(
                    shift=shift_c, candidates=[cand_c_cap], batch_mode=True
                ),
            ),
        ]
    )
    assert cap_plan.total_filled_slots <= 1

    # (10) Evaluator merged validator flags an invalid partial plan selecting B against D.
    corrupted_plan = replace(
        joint_plan,
        total_filled_slots=1,
        shift_outcomes={
            shift_b.shift_id: joint_plan.shift_outcomes[shift_b.shift_id],
            shift_c.shift_id: replace(
                joint_plan.shift_outcomes[shift_c.shift_id],
                filled_slots=0,
                uncovered_slots=1,
                status="uncovered",
                selected_allocations=[],
            ),
        },
    )
    corrupted_metrics = evaluate_plan_metrics(
        plan=corrupted_plan,
        problems=[batch_prob_b, batch_prob_c],
        retrieval_recall=1.0,
    )
    assert corrupted_metrics.compliance_violations >= 1


def test_m321_fixed_assignment_between_two_proposed_shifts() -> None:
    """Verify B_opt -> E_fixed -> C_opt allows both even when B->C direct transfer is unknown."""
    engine = DeterministicComplianceEngine()
    agency_id = uuid4()
    anchor = datetime(2026, 12, 26, 13, 0, tzinfo=UTC)
    settings: dict[str, object] = {
        "max_travel_km": 40,
        "min_transfer_buffer_minutes": 10,
        "fail_closed_unknown_travel": True,
        "region_distances": {
            "HomeHub->ZoneB": {"distance_km": 10, "travel_minutes": 15},
            "HomeHub->ZoneC": {"distance_km": 10, "travel_minutes": 15},
            "HomeHub->ZoneE": {"distance_km": 10, "travel_minutes": 15},
            "ZoneB->ZoneE": {"distance_km": 5, "travel_minutes": 15},
            "ZoneE->ZoneC": {"distance_km": 5, "travel_minutes": 15},
            # Notice ZoneB->ZoneC is NOT defined (unknown -> fail-closed).
        },
    }
    span_e = ExistingAssignmentSpan(
        assignment_id=uuid4(),
        shift_id=uuid4(),
        client_id=uuid4(),
        start_at=anchor + timedelta(hours=2),  # 10:00-11:00
        end_at=anchor + timedelta(hours=3),
        status="confirmed",
        service_region="ZoneE",
    )
    shift_b = _make_shift(
        agency_id=agency_id,
        start_at=anchor,  # 08:00-09:00
        duration_hours=1,
        service_region="ZoneB",
        agency_settings=settings,
    )
    shift_c = _make_shift(
        agency_id=agency_id,
        start_at=anchor + timedelta(hours=4),  # 12:00-13:00
        duration_hours=1,
        service_region="ZoneC",
        agency_settings=settings,
    )
    cg_id = uuid4()
    avail = [
        {
            "id": uuid4(),
            "start_at": anchor - timedelta(hours=1),
            "end_at": anchor + timedelta(hours=8),
            "availability_status": "available",
        }
    ]
    c_b = _make_candidate(
        shift=shift_b,
        caregiver_id=cg_id,
        home_region="HomeHub",
        availability_windows=avail,
        existing_assignments=[span_e],
    )
    c_c = _make_candidate(
        shift=shift_c,
        caregiver_id=cg_id,
        home_region="HomeHub",
        availability_windows=avail,
        existing_assignments=[span_e],
    )
    probs = [
        SchedulingProblemInput(
            shift=shift_b,
            snapshots_by_caregiver={cg_id: c_b},
            compliance=engine.evaluate_shift(shift=shift_b, candidates=[c_b], batch_mode=True),
        ),
        SchedulingProblemInput(
            shift=shift_c,
            snapshots_by_caregiver={cg_id: c_c},
            compliance=engine.evaluate_shift(shift=shift_c, candidates=[c_c], batch_mode=True),
        ),
    ]
    for solver in (CPSATScheduler(), GreedyScheduler()):
        plan = solver.solve(probs)
        assert plan.total_filled_slots == 2
        metrics = evaluate_plan_metrics(plan=plan, problems=probs, retrieval_recall=1.0)
        assert metrics.compliance_violations == 0
