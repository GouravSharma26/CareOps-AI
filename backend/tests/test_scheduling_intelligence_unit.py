"""Offline unit tests for Milestone 3 Scheduling Intelligence engines & evaluation."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from pydantic import SecretStr

from app.domain.scheduling import (
    CaregiverCandidateSnapshot,
    CPSATScheduler,
    CredentialRequirementSpec,
    DeterministicComplianceEngine,
    ExistingAssignmentSpan,
    SchedulingProblemInput,
    ShiftSchedulingContext,
    SkillRequirementSpec,
    SolverWeights,
)
from app.evaluation.scheduling_benchmark import (
    benchmark_synthetic_profile,
    build_contention_stress_problems,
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
