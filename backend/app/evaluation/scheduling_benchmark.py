"""Reproducible evaluation harness comparing Greedy baseline vs OR-Tools CP-SAT."""

from collections import defaultdict
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from math import sqrt
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy.orm import Session

from app.domain.scheduling import (
    CandidateRetrievalEngine,
    CaregiverCandidateSnapshot,
    CPSATScheduler,
    CredentialRequirementSpec,
    DeterministicComplianceEngine,
    ExistingAssignmentSpan,
    GreedyScheduler,
    OptimizationPlan,
    SchedulingProblemInput,
    ShiftSchedulingContext,
    SkillRequirementSpec,
    SolverWeights,
    collect_caregiver_fixed_nodes,
    compute_existing_minutes_by_week,
    count_merged_sequence_violations,
    split_interval_by_agency_weeks,
)
from app.domain.scheduling.compliance import _resolve_soft_overtime_threshold
from app.repositories.scheduling_repository import SchedulingRepository
from app.schemas.scheduling import (
    BenchmarkRunResponse,
    ObjectiveBreakdownRead,
    StrategyBenchmarkMetricsRead,
)
from app.simulation.generators.synthetic_data import (
    DATASET_VERSION,
    DEFAULT_ANCHOR_UTC,
    generate_synthetic_dataset,
)


def build_problems_from_agency_db(
    *,
    session: Session,
    agency_id: UUID,
    shift_ids: list[UUID] | None = None,
) -> tuple[list[SchedulingProblemInput], float | None]:
    """Load uncovered/open shifts from PostgreSQL and compute Candidate Retrieval recall."""
    repo = SchedulingRepository(session)
    retrieval = CandidateRetrievalEngine(session)
    compliance = DeterministicComplianceEngine()

    target_ids = (
        list(dict.fromkeys(shift_ids))
        if shift_ids is not None
        else repo.list_open_shift_ids(agency_id=agency_id)
    )
    if not target_ids:
        return [], None

    filtered_batches = retrieval.retrieve_for_shifts(
        agency_id=agency_id, shift_ids=target_ids, include_all_for_audit=False
    )
    exhaustive_batches = retrieval.retrieve_for_shifts(
        agency_id=agency_id, shift_ids=target_ids, include_all_for_audit=True
    )

    problems: list[SchedulingProblemInput] = []
    total_true_eligible = 0
    total_retrieved_eligible = 0

    for sid in target_ids:
        f_batch = filtered_batches[sid]
        e_batch = exhaustive_batches[sid]
        if f_batch.shift.status in ("archived", "cancelled", "completed"):
            continue
        if f_batch.shift.remaining_slots <= 0:
            continue

        f_summary = compliance.evaluate_shift(
            shift=f_batch.shift,
            candidates=f_batch.retrieved_candidates,
            batch_mode=len(target_ids) > 1,
        )
        e_summary = compliance.evaluate_shift(
            shift=e_batch.shift,
            candidates=e_batch.retrieved_candidates,
            batch_mode=len(target_ids) > 1,
        )

        true_eligible_ids = {c.caregiver_id for c in e_summary.candidates if c.eligible}
        retrieved_eligible_ids = {c.caregiver_id for c in f_summary.candidates if c.eligible}
        total_true_eligible += len(true_eligible_ids)
        total_retrieved_eligible += len(true_eligible_ids & retrieved_eligible_ids)

        problems.append(
            SchedulingProblemInput(
                shift=f_batch.shift,
                snapshots_by_caregiver={c.caregiver_id: c for c in f_batch.retrieved_candidates},
                compliance=f_summary,
            )
        )

    recall: float | None = (
        float(total_retrieved_eligible) / float(total_true_eligible)
        if total_true_eligible > 0
        else None
    )
    return problems, recall


def build_problems_from_synthetic_profile(
    *,
    profile: str = "eval",
    seed: int = 42,
    agency_index: int = 0,
) -> tuple[list[SchedulingProblemInput], str, float | None]:
    """Build reproducible scheduling problems directly from the seeded synthetic generator."""
    dataset = generate_synthetic_dataset(
        profile_name=profile, seed=seed, anchor_utc=DEFAULT_ANCHOR_UTC
    )
    compliance = DeterministicComplianceEngine()

    agency_rec = dataset.agencies[agency_index]
    agency_id = agency_rec.entity_id

    skills_by_id = {
        sk_rec.entity_id: sk_rec.payload
        for sk_rec in dataset.skills
        if sk_rec.payload.agency_id == agency_id
    }
    cg_skills: dict[UUID, dict[UUID, int]] = defaultdict(dict)
    cg_skill_verified: dict[UUID, dict[UUID, bool]] = defaultdict(dict)
    for sk_link in dataset.caregiver_skills:
        if sk_link.payload.agency_id == agency_id:
            cg_skills[sk_link.payload.caregiver_id][sk_link.payload.skill_id] = (
                sk_link.payload.proficiency
            )
            cg_skill_verified[sk_link.payload.caregiver_id][sk_link.payload.skill_id] = (
                sk_link.payload.verified_at is not None
            )

    cg_creds: dict[UUID, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for cred_rec in dataset.credentials:
        if cred_rec.payload.agency_id == agency_id:
            cg_creds[cred_rec.payload.caregiver_id][cred_rec.payload.credential_type].append(
                {
                    "id": cred_rec.entity_id,
                    "credential_type": cred_rec.payload.credential_type,
                    "status": cred_rec.payload.status,
                    "issued_at": cred_rec.payload.issued_at,
                    "expires_at": cred_rec.payload.expires_at,
                    "invalidated_at": cred_rec.payload.invalidated_at,
                    "invalidation_reason": cred_rec.payload.invalidation_reason,
                }
            )

    cg_avail: dict[UUID, list[dict[str, Any]]] = defaultdict(list)
    for av_rec in dataset.availability_windows:
        if av_rec.payload.agency_id == agency_id:
            cg_avail[av_rec.payload.caregiver_id].append(
                {
                    "id": av_rec.entity_id,
                    "start_at": av_rec.payload.start_at,
                    "end_at": av_rec.payload.end_at,
                    "availability_status": av_rec.payload.availability_status,
                }
            )

    shift_client = {
        sh.entity_id: sh.payload.client_id
        for sh in dataset.shifts
        if sh.payload.agency_id == agency_id
    }
    shift_region = {
        sh.entity_id: sh.payload.service_region
        for sh in dataset.shifts
        if sh.payload.agency_id == agency_id
    }
    cg_assigns: dict[UUID, list[ExistingAssignmentSpan]] = defaultdict(list)
    shift_assigns: dict[UUID, list[Any]] = defaultdict(list)
    cg_continuity_events: dict[tuple[UUID, UUID], list[tuple[UUID, datetime]]] = defaultdict(list)
    for assign_rec in dataset.shift_assignments:
        if assign_rec.payload.agency_id != agency_id:
            continue
        shift_assigns[assign_rec.payload.shift_id].append(assign_rec.payload)
        if assign_rec.payload.status in ("confirmed", "completed"):
            cid = shift_client.get(assign_rec.payload.shift_id)
            s_reg = shift_region.get(assign_rec.payload.shift_id, "")
            cg_assigns[assign_rec.payload.caregiver_id].append(
                ExistingAssignmentSpan(
                    assignment_id=assign_rec.entity_id,
                    shift_id=assign_rec.payload.shift_id,
                    client_id=cid,
                    status=assign_rec.payload.status,
                    start_at=assign_rec.payload.assignment_start_at,
                    end_at=assign_rec.payload.assignment_end_at,
                    service_region=s_reg,
                )
            )
            if cid is not None:
                cg_continuity_events[(assign_rec.payload.caregiver_id, cid)].append(
                    (assign_rec.payload.shift_id, assign_rec.payload.assignment_end_at)
                )

    shift_reqs: dict[UUID, list[SkillRequirementSpec]] = defaultdict(list)
    for req_rec in dataset.shift_requirements:
        if req_rec.payload.agency_id != agency_id:
            continue
        sk = skills_by_id.get(req_rec.payload.skill_id)
        shift_reqs[req_rec.payload.shift_id].append(
            SkillRequirementSpec(
                skill_id=req_rec.payload.skill_id,
                skill_code=sk.code if sk else str(req_rec.payload.skill_id),
                skill_name=sk.name if sk else str(req_rec.payload.skill_id),
                minimum_proficiency=req_rec.payload.minimum_proficiency,
                is_mandatory=req_rec.payload.is_mandatory,
            )
        )

    snapshots: dict[UUID, CaregiverCandidateSnapshot] = {}
    for cg_rec in dataset.caregivers:
        if cg_rec.payload.agency_id != agency_id:
            continue
        snapshots[cg_rec.entity_id] = CaregiverCandidateSnapshot(
            caregiver_id=cg_rec.entity_id,
            agency_id=agency_id,
            synthetic_code=cg_rec.payload.synthetic_code,
            display_name=cg_rec.payload.display_name,
            status=cg_rec.payload.status,
            home_region=cg_rec.payload.home_region,
            max_weekly_minutes=cg_rec.payload.max_weekly_minutes,
            skills_by_id=dict(cg_skills[cg_rec.entity_id]),
            verified_skills_by_id=dict(cg_skill_verified[cg_rec.entity_id]),
            credentials_by_type=dict(cg_creds[cg_rec.entity_id]),
            availability_windows=sorted(
                cg_avail[cg_rec.entity_id], key=lambda item: item["start_at"]
            ),
            existing_assignments=list(cg_assigns[cg_rec.entity_id]),
            client_continuity_visits={},
        )

    problems: list[SchedulingProblemInput] = []
    total_true_eligible = 0
    total_retrieved_eligible = 0

    for sh_rec in dataset.shifts:
        if sh_rec.payload.agency_id != agency_id:
            continue
        if sh_rec.payload.status not in ("uncovered", "scheduled", "in_recovery"):
            continue
        assigns = shift_assigns[sh_rec.entity_id]
        confirmed_count = sum(1 for a in assigns if a.status == "confirmed")
        remaining = max(0, sh_rec.payload.required_staff_count - confirmed_count)
        if remaining <= 0:
            continue

        ctx = ShiftSchedulingContext(
            shift_id=sh_rec.entity_id,
            agency_id=agency_id,
            agency_timezone=agency_rec.payload.timezone,
            agency_settings=dict(agency_rec.payload.settings_json),
            client_id=sh_rec.payload.client_id,
            external_ref=sh_rec.payload.external_ref,
            start_at=sh_rec.payload.start_at,
            end_at=sh_rec.payload.end_at,
            duration_minutes=int(
                (sh_rec.payload.end_at - sh_rec.payload.start_at).total_seconds() // 60
            ),
            service_region=sh_rec.payload.service_region,
            status=sh_rec.payload.status,
            urgency=sh_rec.payload.urgency,
            required_staff_count=sh_rec.payload.required_staff_count,
            confirmed_staff_count=confirmed_count,
            remaining_slots=remaining,
            shift_version=1,
            skill_requirements=list(shift_reqs[sh_rec.entity_id]),
            credential_requirements=[
                CredentialRequirementSpec("CPR_FIRST_AID", True),
                CredentialRequirementSpec("BACKGROUND_CHECK", True),
            ],
            active_assignment_caregiver_ids=frozenset(
                a.caregiver_id for a in assigns if a.status in ("proposed", "confirmed")
            ),
        )
        per_shift_snaps: dict[UUID, CaregiverCandidateSnapshot] = {}
        coarse_snaps: list[CaregiverCandidateSnapshot] = []
        for cg_id, base_snap in snapshots.items():
            prior_visits = sum(
                1
                for ex_sid, ex_end in cg_continuity_events.get((cg_id, ctx.client_id), [])
                if ex_end <= ctx.start_at and ex_sid != ctx.shift_id
            )
            snap_s = replace(
                base_snap,
                client_continuity_visits={ctx.client_id: prior_visits} if prior_visits > 0 else {},
            )
            per_shift_snaps[cg_id] = snap_s

            has_avail = any(
                w["availability_status"] in ("available", "preferred")
                and w["end_at"] > ctx.start_at
                and w["start_at"] < ctx.end_at
                for w in snap_s.availability_windows
            )
            if (
                snap_s.status == "active"
                and cg_id not in ctx.active_assignment_caregiver_ids
                and has_avail
            ):
                coarse_snaps.append(snap_s)

        full_summary = compliance.evaluate_shift(
            shift=ctx,
            candidates=list(per_shift_snaps.values()),
            batch_mode=True,
        )
        coarse_summary = compliance.evaluate_shift(
            shift=ctx,
            candidates=coarse_snaps,
            batch_mode=True,
        )
        true_ids = {c.caregiver_id for c in full_summary.candidates if c.eligible}
        coarse_ids = {c.caregiver_id for c in coarse_summary.candidates if c.eligible}
        total_true_eligible += len(true_ids)
        total_retrieved_eligible += len(true_ids & coarse_ids)

        problems.append(
            SchedulingProblemInput(
                shift=ctx,
                snapshots_by_caregiver={s.caregiver_id: s for s in coarse_snaps},
                compliance=coarse_summary,
            )
        )

    recall: float | None = (
        float(total_retrieved_eligible) / float(total_true_eligible)
        if total_true_eligible > 0
        else None
    )
    return problems, dataset.checksum, recall


def build_contention_stress_problems() -> list[SchedulingProblemInput]:
    """Construct a deterministic resource-contention scenario where CP-SAT outperforms Greedy."""
    anchor = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    agency_id = uuid5(UUID("00000000-0000-0000-0000-000000000001"), "stress-agency")
    skill_id = uuid5(agency_id, "ADL_SUPPORT")
    client_1 = uuid5(agency_id, "client-1")
    client_2 = uuid5(agency_id, "client-2")

    # Caregiver A (Northside) is slightly preferred on Shift 1 (high urgency),
    # Caregiver B (Midtown) can ONLY cover Shift 1 (Midtown unavailable during Shift 2!).
    # Greedy grabs Caregiver A for Shift 1 (lower travel=4km vs 11km) and leaves Shift 2 uncovered.
    # OR-Tools CP-SAT assigns B -> Shift 1 and A -> Shift 2, achieving 100% coverage!
    cg_a_id = uuid5(agency_id, "cg-a")
    cg_b_id = uuid5(agency_id, "cg-b")

    def _valid_creds(cg_key: str) -> dict[str, list[dict[str, Any]]]:
        return {
            "CPR_FIRST_AID": [
                {
                    "id": uuid5(agency_id, f"{cg_key}-cpr"),
                    "credential_type": "CPR_FIRST_AID",
                    "status": "valid",
                    "issued_at": anchor - timedelta(days=60),
                    "expires_at": anchor + timedelta(days=180),
                    "invalidated_at": None,
                }
            ],
            "BACKGROUND_CHECK": [
                {
                    "id": uuid5(agency_id, f"{cg_key}-bg"),
                    "credential_type": "BACKGROUND_CHECK",
                    "status": "valid",
                    "issued_at": anchor - timedelta(days=60),
                    "expires_at": anchor + timedelta(days=180),
                    "invalidated_at": None,
                }
            ],
        }

    cg_a = CaregiverCandidateSnapshot(
        caregiver_id=cg_a_id,
        agency_id=agency_id,
        synthetic_code="CG-STRESS-A",
        display_name="Caregiver Stress A",
        status="active",
        home_region="Northside",
        max_weekly_minutes=2400,
        skills_by_id={skill_id: 4},
        verified_skills_by_id={skill_id: True},
        credentials_by_type=_valid_creds("a"),
        availability_windows=[
            {
                "id": uuid5(agency_id, "av-a-all"),
                "start_at": anchor,
                "end_at": anchor + timedelta(hours=10),
                "availability_status": "available",
            }
        ],
        existing_assignments=[],
        client_continuity_visits={},
    )
    # Caregiver B is available for Shift 1 [08:00, 12:00] ONLY, not Shift 2 [09:00, 13:00]
    cg_b = CaregiverCandidateSnapshot(
        caregiver_id=cg_b_id,
        agency_id=agency_id,
        synthetic_code="CG-STRESS-B",
        display_name="Caregiver Stress B",
        status="active",
        home_region="Midtown",
        max_weekly_minutes=2400,
        skills_by_id={skill_id: 4},
        verified_skills_by_id={skill_id: True},
        credentials_by_type=_valid_creds("b"),
        availability_windows=[
            {
                "id": uuid5(agency_id, "av-b-morning"),
                "start_at": anchor,
                "end_at": anchor + timedelta(hours=4),
                "availability_status": "available",
            }
        ],
        existing_assignments=[],
        client_continuity_visits={},
    )

    s1 = ShiftSchedulingContext(
        shift_id=uuid5(agency_id, "shift-1"),
        agency_id=agency_id,
        agency_timezone="America/New_York",
        agency_settings={},
        client_id=client_1,
        external_ref="SH-STRESS-1",
        start_at=anchor,
        end_at=anchor + timedelta(hours=4),
        duration_minutes=240,
        service_region="Northside",
        status="uncovered",
        urgency="high",
        required_staff_count=1,
        confirmed_staff_count=0,
        remaining_slots=1,
        shift_version=1,
        skill_requirements=[SkillRequirementSpec(skill_id, "ADL_SUPPORT", "ADL", 2, True)],
        credential_requirements=[
            CredentialRequirementSpec("CPR_FIRST_AID", True),
            CredentialRequirementSpec("BACKGROUND_CHECK", True),
        ],
        active_assignment_caregiver_ids=frozenset(),
    )
    s2 = ShiftSchedulingContext(
        shift_id=uuid5(agency_id, "shift-2"),
        agency_id=agency_id,
        agency_timezone="America/New_York",
        agency_settings={},
        client_id=client_2,
        external_ref="SH-STRESS-2",
        start_at=anchor + timedelta(hours=1),
        end_at=anchor + timedelta(hours=5),
        duration_minutes=240,
        service_region="Northside",
        status="uncovered",
        urgency="medium",
        required_staff_count=1,
        confirmed_staff_count=0,
        remaining_slots=1,
        shift_version=1,
        skill_requirements=[SkillRequirementSpec(skill_id, "ADL_SUPPORT", "ADL", 2, True)],
        credential_requirements=[
            CredentialRequirementSpec("CPR_FIRST_AID", True),
            CredentialRequirementSpec("BACKGROUND_CHECK", True),
        ],
        active_assignment_caregiver_ids=frozenset(),
    )

    compliance = DeterministicComplianceEngine()
    snaps = {cg_a_id: cg_a, cg_b_id: cg_b}
    return [
        SchedulingProblemInput(
            shift=s1,
            snapshots_by_caregiver=snaps,
            compliance=compliance.evaluate_shift(shift=s1, candidates=[cg_a, cg_b]),
        ),
        SchedulingProblemInput(
            shift=s2,
            snapshots_by_caregiver=snaps,
            compliance=compliance.evaluate_shift(shift=s2, candidates=[cg_a, cg_b]),
        ),
    ]


def build_multi_stop_travel_stress_problems() -> list[SchedulingProblemInput]:
    """Construct a 3-stop sequential chain where A->B->C is feasible but A->C is unknown."""
    anchor = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
    agency_id = uuid5(UUID("00000000-0000-0000-0000-000000000002"), "multi-stop-agency")
    skill_id = uuid5(agency_id, "ADL_SUPPORT")
    settings: dict[str, Any] = {
        "region_distances": {
            "HubA->HubB": {"distance_km": 6, "travel_minutes": 15},
            "HubB->HubC": {"distance_km": 8, "travel_minutes": 20},
        },
        "directional_travel_only": True,
        "fail_closed_unknown_travel": True,
    }
    cg_id = uuid5(agency_id, "cg-chain")
    cg = CaregiverCandidateSnapshot(
        caregiver_id=cg_id,
        agency_id=agency_id,
        synthetic_code="CG-CHAIN-01",
        display_name="Chain Caregiver",
        status="active",
        home_region="HubB",
        max_weekly_minutes=2400,
        skills_by_id={skill_id: 4},
        verified_skills_by_id={skill_id: True},
        credentials_by_type={
            "CPR_FIRST_AID": [
                {
                    "id": uuid5(agency_id, "chain-cpr"),
                    "credential_type": "CPR_FIRST_AID",
                    "status": "valid",
                    "issued_at": anchor - timedelta(days=30),
                    "expires_at": anchor + timedelta(days=180),
                    "invalidated_at": None,
                }
            ],
            "BACKGROUND_CHECK": [
                {
                    "id": uuid5(agency_id, "chain-bg"),
                    "credential_type": "BACKGROUND_CHECK",
                    "status": "valid",
                    "issued_at": anchor - timedelta(days=30),
                    "expires_at": anchor + timedelta(days=180),
                    "invalidated_at": None,
                }
            ],
        },
        availability_windows=[
            {
                "id": uuid5(agency_id, "chain-avail"),
                "start_at": anchor,
                "end_at": anchor + timedelta(hours=10),
                "availability_status": "available",
            }
        ],
        existing_assignments=[],
        client_continuity_visits={},
    )
    # Note cg home_region="HubB": give cg reachability edges to HubA, HubB, HubC as well:
    settings["region_distances"]["HubB->HubA"] = {"distance_km": 6, "travel_minutes": 15}
    settings["region_distances"]["HubB->HubB"] = {"distance_km": 2, "travel_minutes": 5}
    # Intentionally omit HubA->HubC so direct A->C is unknown (must go A->B->C)

    shifts = [
        ShiftSchedulingContext(
            shift_id=uuid5(agency_id, "stop-a"),
            agency_id=agency_id,
            agency_timezone="America/New_York",
            agency_settings=settings,
            client_id=uuid5(agency_id, "c-a"),
            external_ref="SH-CHAIN-A",
            start_at=anchor,
            end_at=anchor + timedelta(hours=2),
            duration_minutes=120,
            service_region="HubA",
            status="uncovered",
            urgency="medium",
            required_staff_count=1,
            confirmed_staff_count=0,
            remaining_slots=1,
            shift_version=1,
            skill_requirements=[SkillRequirementSpec(skill_id, "ADL_SUPPORT", "ADL", 2, True)],
            credential_requirements=[
                CredentialRequirementSpec("CPR_FIRST_AID", True),
                CredentialRequirementSpec("BACKGROUND_CHECK", True),
            ],
            active_assignment_caregiver_ids=frozenset(),
        ),
        ShiftSchedulingContext(
            shift_id=uuid5(agency_id, "stop-b"),
            agency_id=agency_id,
            agency_timezone="America/New_York",
            agency_settings=settings,
            client_id=uuid5(agency_id, "c-b"),
            external_ref="SH-CHAIN-B",
            start_at=anchor + timedelta(hours=2, minutes=30),
            end_at=anchor + timedelta(hours=4, minutes=30),
            duration_minutes=120,
            service_region="HubB",
            status="uncovered",
            urgency="medium",
            required_staff_count=1,
            confirmed_staff_count=0,
            remaining_slots=1,
            shift_version=1,
            skill_requirements=[SkillRequirementSpec(skill_id, "ADL_SUPPORT", "ADL", 2, True)],
            credential_requirements=[
                CredentialRequirementSpec("CPR_FIRST_AID", True),
                CredentialRequirementSpec("BACKGROUND_CHECK", True),
            ],
            active_assignment_caregiver_ids=frozenset(),
        ),
        ShiftSchedulingContext(
            shift_id=uuid5(agency_id, "stop-c"),
            agency_id=agency_id,
            agency_timezone="America/New_York",
            agency_settings=settings,
            client_id=uuid5(agency_id, "c-c"),
            external_ref="SH-CHAIN-C",
            start_at=anchor + timedelta(hours=5),
            end_at=anchor + timedelta(hours=7),
            duration_minutes=120,
            service_region="HubC",
            status="uncovered",
            urgency="medium",
            required_staff_count=1,
            confirmed_staff_count=0,
            remaining_slots=1,
            shift_version=1,
            skill_requirements=[SkillRequirementSpec(skill_id, "ADL_SUPPORT", "ADL", 2, True)],
            credential_requirements=[
                CredentialRequirementSpec("CPR_FIRST_AID", True),
                CredentialRequirementSpec("BACKGROUND_CHECK", True),
            ],
            active_assignment_caregiver_ids=frozenset(),
        ),
    ]
    comp = DeterministicComplianceEngine()
    snaps = {cg_id: cg}
    return [
        SchedulingProblemInput(
            shift=s,
            snapshots_by_caregiver=snaps,
            compliance=comp.evaluate_shift(shift=s, candidates=[cg], batch_mode=len(shifts) > 1),
        )
        for s in shifts
    ]


def evaluate_plan_metrics(
    *,
    plan: OptimizationPlan,
    problems: list[SchedulingProblemInput],
    retrieval_recall: float | None,
) -> StrategyBenchmarkMetricsRead:
    """Independently score a solver plan on coverage, compliance, travel, overtime, & fairness."""
    total_shifts = len(problems)
    total_required = plan.total_required_slots
    filled = plan.total_filled_slots
    fully_covered = sum(
        1
        for out in plan.shift_outcomes.values()
        if out.required_slots > 0 and out.filled_slots == out.required_slots
    )

    compliance_violations = 0
    total_travel_km = 0
    total_continuity = 0
    preferred_matches = 0

    assigned_shifts: dict[UUID, list[ShiftSchedulingContext]] = defaultdict(list)
    cg_week_totals: dict[tuple[UUID, str], tuple[int, int, int]] = {}
    snaps_by_cg: dict[UUID, list[CaregiverCandidateSnapshot]] = defaultdict(list)
    settings_by_cg: dict[UUID, dict[str, Any]] = {}

    for prob in problems:
        shift = prob.shift
        for cg_id, snap in prob.snapshots_by_caregiver.items():
            snaps_by_cg[cg_id].append(snap)
            if cg_id not in settings_by_cg:
                settings_by_cg[cg_id] = shift.agency_settings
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
            ex_by_wk = compute_existing_minutes_by_week(
                spans=[(sp.start_at, sp.end_at, sp.status) for sp in snap.existing_assignments],
                agency_timezone=shift.agency_timezone,
            )
            for sl in shift_slices:
                key = (cand.caregiver_id, sl.week_key)
                if key not in cg_week_totals:
                    cg_week_totals[key] = (
                        ex_by_wk.get(sl.week_key, 0),
                        cand.max_weekly_minutes,
                        thresh,
                    )

        cand_by_id = {c.caregiver_id: c for c in prob.compliance.candidates}
        outcome = plan.shift_outcomes[shift.shift_id]
        for alloc in outcome.selected_allocations:
            cand_res = cand_by_id.get(alloc.caregiver_id)
            if cand_res is None or not cand_res.eligible:
                compliance_violations += 1
            assigned_shifts[alloc.caregiver_id].append(shift)

            exceeded_any_week = False
            for sl in shift_slices:
                key = (alloc.caregiver_id, sl.week_key)
                cur_m, cap_m, th_m = cg_week_totals[key]
                new_m = cur_m + sl.minutes
                if new_m > cap_m:
                    exceeded_any_week = True
                cg_week_totals[key] = (new_m, cap_m, th_m)
            if exceeded_any_week:
                compliance_violations += 1

            total_travel_km += alloc.travel_km
            total_continuity += alloc.continuity_visits
            if alloc.preference_score > 0:
                preferred_matches += 1

    for cg_id, cg_selected in assigned_shifts.items():
        fixed_nodes = collect_caregiver_fixed_nodes(
            snapshots=snaps_by_cg.get(cg_id, []),
            default_agency_settings=settings_by_cg.get(cg_id),
        )
        compliance_violations += count_merged_sequence_violations(
            fixed_nodes=fixed_nodes,
            selected_shifts=cg_selected,
        )

    total_soft_ot = sum(max(0, tot - th) for tot, _cap, th in cg_week_totals.values())
    util_bps = [
        int(round((10_000 * tot) / cap)) for tot, cap, _th in cg_week_totals.values() if cap > 0
    ]
    max_util = max(util_bps) if util_bps else 0
    if len(util_bps) >= 2:
        mean_u = sum(util_bps) / len(util_bps)
        stddev_bp = sqrt(sum((u - mean_u) ** 2 for u in util_bps) / len(util_bps))
    else:
        stddev_bp = 0.0

    fill_rate = float(filled) / float(total_required) if total_required > 0 else 1.0
    mean_travel = float(total_travel_km) / float(filled) if filled > 0 else 0.0

    return StrategyBenchmarkMetricsRead(
        solver_mode=plan.solver_mode,
        solver_termination_status=plan.solver_termination_status,
        coverage_outcome=plan.coverage_outcome,
        total_shifts=total_shifts,
        total_required_slots=total_required,
        filled_slots=filled,
        slot_fill_rate=round(fill_rate, 4),
        fully_covered_shifts=fully_covered,
        compliance_violations=compliance_violations,
        total_travel_km=total_travel_km,
        mean_travel_km=round(mean_travel, 2),
        total_soft_overtime_minutes=total_soft_ot,
        max_utilization_bp=max_util,
        workload_utilization_stddev_bp=round(stddev_bp, 2),
        total_continuity_visits=total_continuity,
        preferred_window_matches=preferred_matches,
        retrieval_recall=round(retrieval_recall, 4) if retrieval_recall is not None else None,
        solver_runtime_ms=round(plan.runtime_ms, 3),
        objective_breakdown=ObjectiveBreakdownRead(**asdict(plan.objective_breakdown)),
    )


def run_paired_benchmark(
    *,
    problems: list[SchedulingProblemInput],
    dataset_name: str,
    profile: str,
    seed: int | None = None,
    dataset_checksum: str | None = None,
    retrieval_recall: float | None = 1.0,
    weights: SolverWeights | None = None,
) -> BenchmarkRunResponse:
    """Execute Greedy Baseline and OR-Tools CP-SAT side-by-side on identical inputs."""
    greedy_plan = GreedyScheduler(weights=weights).solve(problems)
    cpsat_plan = CPSATScheduler(weights=weights).solve(problems)

    return BenchmarkRunResponse(
        dataset_name=dataset_name,
        profile=profile,
        seed=seed,
        dataset_checksum=dataset_checksum,
        greedy=evaluate_plan_metrics(
            plan=greedy_plan,
            problems=problems,
            retrieval_recall=retrieval_recall,
        ),
        ortools_cpsat=evaluate_plan_metrics(
            plan=cpsat_plan,
            problems=problems,
            retrieval_recall=retrieval_recall,
        ),
    )


def benchmark_synthetic_profile(
    *,
    profile: str = "eval",
    seed: int = 42,
) -> BenchmarkRunResponse:
    """Convenience entrypoint benchmarking a reproducible synthetic profile."""
    problems, checksum, recall = build_problems_from_synthetic_profile(
        profile=profile, seed=seed, agency_index=0
    )
    return run_paired_benchmark(
        problems=problems,
        dataset_name=f"{DATASET_VERSION}:{profile}:seed={seed}",
        profile=profile,
        seed=seed,
        dataset_checksum=checksum,
        retrieval_recall=recall,
    )
