"""Pydantic v2 contracts for Scheduling Intelligence recommendations, evidence, & benchmarks."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMBaseModel

SolverModeSchema = Literal["ortools_cpsat", "greedy_baseline"]
SolverTerminationStatusSchema = Literal[
    "OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN", "MODEL_INVALID"
]
CoverageOutcomeSchema = Literal["full", "partial", "uncovered"]


class RuleCheckRead(BaseModel):
    """Observable outcome of a single deterministic compliance rule."""

    rule_code: str
    outcome: Literal["pass", "fail", "unknown"]
    evidence_ref: str | None = None
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class CandidateComplianceRead(BaseModel):
    """Compliance assessment and soft-scoring features for one candidate caregiver."""

    caregiver_id: UUID
    synthetic_code: str
    display_name: str
    home_region: str
    eligible: bool
    rule_checks: list[RuleCheckRead]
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
    weekly_slices: list[dict[str, Any]] = Field(default_factory=list)


class ShiftCandidatesResponse(BaseModel):
    """Response for `GET /shifts/{shift_id}/candidates`."""

    shift_id: UUID
    external_ref: str
    remaining_slots: int
    total_agency_caregivers: int
    retrieved_count: int
    eligible_count: int
    excluded_by_pre_filter: dict[str, int]
    rejected_by_rule: dict[str, int]
    unknown_by_rule: dict[str, int]
    uncovered_explanation: str | None = None
    retrieval_ms: float
    candidates: list[CandidateComplianceRead]


class ObjectiveBreakdownRead(BaseModel):
    """Decomposed optimization objective metrics."""

    total_objective: int
    uncovered_cost: int
    travel_cost: int
    overtime_cost: int
    fairness_cost: int
    preference_bonus: int
    continuity_bonus: int
    skill_bonus: int
    max_utilization_bp: int


class ShiftCandidateAllocationRead(BaseModel):
    """Selected or alternative caregiver recommendation with trade-off summary."""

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


class ShiftCredentialRequirementCreateRequest(BaseModel):
    """Request to attach an explicit credential requirement to a shift."""

    credential_type: str = Field(min_length=2, max_length=80)
    is_mandatory: bool = True


class ShiftCredentialRequirementRead(ORMBaseModel):
    """Serialized shift credential requirement row."""

    id: UUID
    agency_id: UUID
    shift_id: UUID
    credential_type: str
    is_mandatory: bool
    created_at: datetime
    updated_at: datetime


class RecommendationGenerateRequest(BaseModel):
    """Request parameters for generating a coordinator-reviewable recommendation."""

    solver_mode: SolverModeSchema = "ortools_cpsat"
    persist: bool = True


class SchedulingRecommendationRead(ORMBaseModel):
    """Persisted or transient explainable scheduling recommendation snapshot."""

    id: UUID | None = None
    agency_id: UUID
    shift_id: UUID
    batch_run_id: UUID | None = None
    solver_mode: str
    solver_termination_status: SolverTerminationStatusSchema = "OPTIMAL"
    coverage_outcome: CoverageOutcomeSchema = "uncovered"
    status: str
    shift_version_snapshot: int
    credential_policy_hash: str = ""
    scheduling_policy_fingerprint: str = ""
    required_slots: int
    filled_slots: int
    objective_value: int | None
    objective_breakdown_json: dict[str, Any]
    compliance_summary_json: dict[str, Any]
    recommendations_json: dict[str, Any]
    infeasibility_reason: str | None
    explanation_summary: str
    runtime_ms: float
    created_by_actor: str
    created_at: datetime | None = None


class BatchOptimizeRequest(BaseModel):
    """Request for joint multi-shift recovery optimization."""

    shift_ids: list[UUID] | None = None
    solver_mode: SolverModeSchema = "ortools_cpsat"
    persist: bool = True


class BatchShiftOutcomeRead(BaseModel):
    """Per-shift summary produced during batch optimization."""

    recommendation_id: UUID | None = None
    shift_id: UUID
    external_ref: str
    urgency: str
    required_slots: int
    filled_slots: int
    uncovered_slots: int
    status: str
    selected_allocations: list[ShiftCandidateAllocationRead]
    ranked_alternatives: list[ShiftCandidateAllocationRead]
    uncovered_explanation: str | None = None
    rejected_by_rule: dict[str, int]
    unknown_by_rule: dict[str, int]


class BatchOptimizeResponse(BaseModel):
    """Response for `POST /scheduling/optimize-batch`."""

    batch_run_id: UUID
    solver_mode: str
    solver_termination_status: SolverTerminationStatusSchema
    coverage_outcome: CoverageOutcomeSchema
    solver_status: str
    runtime_ms: float
    total_required_slots: int
    total_filled_slots: int
    pass1_termination_status: SolverTerminationStatusSchema | None = None
    pass2_termination_status: SolverTerminationStatusSchema | None = None
    objective_breakdown: ObjectiveBreakdownRead
    shifts: list[BatchShiftOutcomeRead]


class StrategyBenchmarkMetricsRead(BaseModel):
    """Evaluation metrics recorded for one scheduling strategy."""

    solver_mode: str
    solver_termination_status: SolverTerminationStatusSchema = "OPTIMAL"
    coverage_outcome: CoverageOutcomeSchema = "uncovered"
    total_shifts: int
    total_required_slots: int
    filled_slots: int
    slot_fill_rate: float
    fully_covered_shifts: int
    compliance_violations: int
    total_travel_km: int
    mean_travel_km: float
    total_soft_overtime_minutes: int
    max_utilization_bp: int
    workload_utilization_stddev_bp: float
    total_continuity_visits: int
    preferred_window_matches: int
    retrieval_recall: float | None = None
    solver_runtime_ms: float
    objective_breakdown: ObjectiveBreakdownRead


class BenchmarkRunResponse(BaseModel):
    """Paired evaluation comparing Greedy baseline against OR-Tools CP-SAT."""

    dataset_name: str
    profile: str
    seed: int | None = None
    dataset_checksum: str | None = None
    greedy: StrategyBenchmarkMetricsRead
    ortools_cpsat: StrategyBenchmarkMetricsRead
