"""Typed domain models for Candidate Retrieval, Compliance, Optimization, and Evaluation."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

RuleOutcome = Literal["pass", "fail", "unknown"]
SolverMode = Literal["ortools_cpsat", "greedy_baseline"]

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
    """Confirmed, completed, or active assignment interval affecting overlap/hours."""

    assignment_id: UUID
    shift_id: UUID
    client_id: UUID | None
    status: str
    start_at: datetime
    end_at: datetime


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
