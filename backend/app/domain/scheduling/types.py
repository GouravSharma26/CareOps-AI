"""Typed domain models for Candidate Retrieval, Compliance, Optimization, and Evaluation."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

RuleOutcome = Literal["pass", "fail", "unknown"]
SolverMode = Literal["ortools_cpsat", "greedy_baseline"]
SolverTerminationStatus = Literal["OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN", "MODEL_INVALID"]
CoverageOutcome = Literal["full", "partial", "uncovered"]

DEFAULT_BASELINE_CREDENTIALS: tuple[str, ...] = ("CPR_FIRST_AID", "BACKGROUND_CHECK")


@dataclass(frozen=True)
class SkillRequirementSpec:
    """Normalized skill requirement on a shift."""

    skill_id: UUID
    skill_code: str
    skill_name: str
    minimum_proficiency: int
    is_mandatory: bool


@dataclass(frozen=True)
class CredentialRequirementSpec:
    """Normalized credential requirement on a shift."""

    credential_type: str
    is_mandatory: bool


@dataclass(frozen=True)
class ExistingAssignmentSpan:
    """Confirmed or completed assignment interval & region affecting overlap/hours/travel."""

    assignment_id: UUID
    shift_id: UUID
    client_id: UUID | None
    status: str
    start_at: datetime
    end_at: datetime
    service_region: str = ""


@dataclass(frozen=True)
class CaregiverCandidateSnapshot:
    """Immutable snapshot of a caregiver's facts for deterministic compliance & optimization."""

    caregiver_id: UUID
    agency_id: UUID
    synthetic_code: str
    display_name: str
    status: str
    home_region: str
    max_weekly_minutes: int
    skills_by_id: dict[UUID, int]
    verified_skills_by_id: dict[UUID, bool]
    credentials_by_type: dict[str, list[dict[str, Any]]]
    availability_windows: list[dict[str, Any]]
    existing_assignments: list[ExistingAssignmentSpan]
    client_continuity_visits: dict[UUID, int]
    adjacent_assignments: list[ExistingAssignmentSpan] = field(default_factory=list)


@dataclass(frozen=True)
class ShiftSchedulingContext:
    """Immutable snapshot of an agency-scoped shift and its staffing policy."""

    shift_id: UUID
    agency_id: UUID
    agency_timezone: str
    agency_settings: dict[str, Any]
    client_id: UUID
    external_ref: str
    start_at: datetime
    end_at: datetime
    duration_minutes: int
    service_region: str
    status: str
    urgency: str
    required_staff_count: int
    confirmed_staff_count: int
    remaining_slots: int
    shift_version: int
    skill_requirements: list[SkillRequirementSpec]
    credential_requirements: list[CredentialRequirementSpec]
    active_assignment_caregiver_ids: frozenset[UUID]


@dataclass(frozen=True)
class RuleCheckResult:
    """Outcome and observable evidence for one deterministic compliance rule."""

    rule_code: str
    outcome: RuleOutcome
    evidence_ref: str | None
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CandidateComplianceResult:
    """Complete compliance evaluation and soft-feature summary for one `(shift, caregiver)`."""

    caregiver_id: UUID
    synthetic_code: str
    display_name: str
    home_region: str
    eligible: bool
    rule_checks: list[RuleCheckResult]
    rejection_reasons: list[str]
    unknown_reasons: list[str]
    travel_km: int | None
    travel_minutes: int | None
    existing_week_minutes: int
    projected_week_minutes: int
    max_weekly_minutes: int
    soft_overtime_minutes: int
    preference_score: int
    continuity_visits: int
    skill_bonus: int
    weekly_slices: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class RetrievalBatch:
    """Result returned by CandidateRetrievalEngine for a shift."""

    shift: ShiftSchedulingContext
    retrieved_candidates: list[CaregiverCandidateSnapshot]
    total_agency_caregivers: int
    excluded_by_pre_filter: dict[str, int]
    retrieval_ms: float


@dataclass(frozen=True)
class ShiftComplianceSummary:
    """Shift-level deterministic compliance report including uncovered-shift diagnosis."""

    shift_id: UUID
    remaining_slots: int
    evaluated_count: int
    eligible_count: int
    rejected_by_rule: dict[str, int]
    unknown_by_rule: dict[str, int]
    candidates: list[CandidateComplianceResult]
    uncovered_explanation: str | None


def resolve_shift_credential_specs(
    *,
    agency_settings: dict[str, Any] | None,
    explicit_requirements: list[tuple[str, bool]],
) -> list[CredentialRequirementSpec]:
    """Resolve explicit shift credential policy or agency/default baseline consistently."""
    if explicit_requirements:
        return sorted(
            [
                CredentialRequirementSpec(credential_type=ct.strip(), is_mandatory=bool(mand))
                for ct, mand in explicit_requirements
            ],
            key=lambda s: (s.credential_type, not s.is_mandatory),
        )
    default_creds = (
        agency_settings.get("required_credentials") if isinstance(agency_settings, dict) else None
    )
    if isinstance(default_creds, list) and all(isinstance(x, str) for x in default_creds):
        baseline_types = tuple(default_creds)
    else:
        baseline_types = DEFAULT_BASELINE_CREDENTIALS
    return [
        CredentialRequirementSpec(credential_type=ct, is_mandatory=True)
        for ct in sorted(baseline_types)
    ]


def compute_credential_policy_hash(specs: list[CredentialRequirementSpec]) -> str:
    """Compute canonical SHA-256 hash representing a shift's active credential policy."""
    import hashlib
    import json

    canonical = [
        {"credential_type": s.credential_type.strip(), "is_mandatory": bool(s.is_mandatory)}
        for s in sorted(specs, key=lambda x: (x.credential_type.strip(), not x.is_mandatory))
    ]
    encoded = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_scheduling_policy_fingerprint(
    *,
    agency_timezone: str,
    agency_settings: dict[str, Any] | None,
    credential_requirements: list[CredentialRequirementSpec],
    skill_requirements: list[SkillRequirementSpec],
) -> str:
    """Compute canonical SHA-256 fingerprint of all scheduling policy inputs."""
    import hashlib
    import json

    settings_norm = dict(agency_settings or {})
    canonical = {
        "agency_timezone": agency_timezone.strip(),
        "agency_settings": settings_norm,
        "credential_requirements": [
            {"credential_type": c.credential_type.strip(), "is_mandatory": bool(c.is_mandatory)}
            for c in sorted(
                credential_requirements,
                key=lambda x: (x.credential_type.strip(), not x.is_mandatory),
            )
        ],
        "skill_requirements": [
            {
                "skill_id": str(s.skill_id),
                "minimum_proficiency": int(s.minimum_proficiency),
                "is_mandatory": bool(s.is_mandatory),
            }
            for s in sorted(
                skill_requirements,
                key=lambda x: (str(x.skill_id), int(x.minimum_proficiency), not x.is_mandatory),
            )
        ],
    }
    encoded = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
