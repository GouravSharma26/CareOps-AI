"""Scheduling Intelligence domain engines (retrieval, travel, compliance, optimization)."""

from app.domain.scheduling.compliance import DeterministicComplianceEngine
from app.domain.scheduling.greedy import GreedyScheduler
from app.domain.scheduling.optimizer import (
    CPSATScheduler,
    ObjectiveBreakdown,
    OptimizationPlan,
    PlanStatus,
    SchedulingProblemInput,
    ShiftCandidateAllocation,
    ShiftOptimizationOutcome,
    SolverWeights,
    compute_candidate_marginal_cost,
)
from app.domain.scheduling.retrieval import CandidateRetrievalEngine, compute_agency_week_bounds
from app.domain.scheduling.travel import (
    DEFAULT_MAX_TRAVEL_KM,
    TravelEstimate,
    estimate_region_travel,
    resolve_max_travel_km,
)
from app.domain.scheduling.types import (
    DEFAULT_BASELINE_CREDENTIALS,
    CandidateComplianceResult,
    CaregiverCandidateSnapshot,
    CredentialRequirementSpec,
    ExistingAssignmentSpan,
    RetrievalBatch,
    RuleCheckResult,
    RuleOutcome,
    ShiftComplianceSummary,
    ShiftSchedulingContext,
    SkillRequirementSpec,
    SolverMode,
)

__all__ = [
    "CPSATScheduler",
    "CandidateComplianceResult",
    "CandidateRetrievalEngine",
    "CaregiverCandidateSnapshot",
    "CredentialRequirementSpec",
    "DEFAULT_BASELINE_CREDENTIALS",
    "DEFAULT_MAX_TRAVEL_KM",
    "DeterministicComplianceEngine",
    "ExistingAssignmentSpan",
    "GreedyScheduler",
    "ObjectiveBreakdown",
    "OptimizationPlan",
    "PlanStatus",
    "RetrievalBatch",
    "RuleCheckResult",
    "RuleOutcome",
    "SchedulingProblemInput",
    "ShiftCandidateAllocation",
    "ShiftComplianceSummary",
    "ShiftOptimizationOutcome",
    "ShiftSchedulingContext",
    "SkillRequirementSpec",
    "SolverMode",
    "SolverWeights",
    "TravelEstimate",
    "compute_agency_week_bounds",
    "compute_candidate_marginal_cost",
    "estimate_region_travel",
    "resolve_max_travel_km",
]
