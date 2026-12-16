"""Pydantic schemas for Milestone 4 workflows, agent contracts, traces, and checkpoints."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ORMBaseModel

WorkflowStatus = Literal[
    "received",
    "inspecting",
    "no_recovery_needed",
    "matching",
    "validating",
    "optimizing",
    "proposal_ready",
    "no_candidates",
    "infeasible",
    "offer_drafted",
    "offer_pending",
    "clarification_pending",
    "response_received",
    "approval_pending",
    "all_offers_exhausted",
    "failed_retryable",
    "failed_final",
    "escalated",
    "cancelled",
]


class ShiftRecoveryStartRequest(BaseModel):
    """Explicit API request to start a LangGraph shift-recovery workflow."""

    shift_id: UUID
    solver_mode: Literal["ortools_cpsat", "greedy_baseline"] = "ortools_cpsat"
    use_llm_monitor: bool = False
    reason: str = Field(default="manual_coordinator_recovery", min_length=2, max_length=200)
    trigger_event_id: UUID | None = None


class WorkflowRunRead(ORMBaseModel):
    """Serialized workflow run metadata."""

    id: UUID
    agency_id: UUID
    shift_id: UUID
    trigger_event_id: UUID | None
    recommendation_id: UUID | None
    workflow_type: str
    status: str
    current_node: str
    thread_id: str
    idempotency_key: str | None
    correlation_id: str | None
    initiated_by: str
    error_code: str | None
    error_message: str | None
    metadata_json: dict[str, Any]
    state_snapshot_json: dict[str, Any]
    started_at: datetime
    completed_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class WorkflowTaskRead(ORMBaseModel):
    """Serialized workflow node execution attempt."""

    id: UUID
    agency_id: UUID
    workflow_id: UUID
    node_name: str
    agent_id: str
    status: str
    attempt_count: int
    idempotency_key: str
    input_ref: str | None
    output_ref: str | None
    error_code: str | None = None
    error_summary: str | None = None
    started_at: datetime
    completed_at: datetime | None


class AgentExecutionRead(ORMBaseModel):
    """Serialized agent execution audit trace."""

    id: UUID
    agency_id: UUID
    workflow_id: UUID
    task_id: UUID
    agent_name: str
    agent_version: str
    model_provider: str
    model_name: str
    prompt_version: str
    input_hash: str
    output_json: dict[str, Any]
    status: str
    latency_ms: float
    token_usage_json: dict[str, Any]
    error_code: str | None
    created_at: datetime


class WorkflowEventRead(ORMBaseModel):
    """Serialized chronological workflow transition event."""

    id: UUID
    agency_id: UUID
    workflow_id: UUID
    sequence_no: int
    event_type: str
    from_state: str | None
    to_state: str
    node_name: str
    summary: str
    payload_json: dict[str, Any]
    correlation_id: str | None
    created_at: datetime


class CheckpointMetadataRead(BaseModel):
    """Safe summary of persisted LangGraph checkpoints for a workflow thread."""

    model_config = ConfigDict(extra="forbid")

    backend: Literal["postgres", "memory"]
    thread_id: str
    checkpoint_count: int
    latest_checkpoint_id: str | None
    parent_checkpoint_id: str | None
    next_nodes: list[str]
    persisted: bool


class WorkflowTraceResponse(BaseModel):
    """Complete execution trace, agent outputs, events, & LangGraph checkpoint summary."""

    workflow: WorkflowRunRead
    tasks: list[WorkflowTaskRead]
    agent_executions: list[AgentExecutionRead]
    events: list[WorkflowEventRead]
    checkpoint: CheckpointMetadataRead


class AgentContractRead(BaseModel):
    """Static metadata describing one registered CareOps AI agent."""

    agent_id: str
    agent_name: str
    version: str
    purpose: str
    non_goals: list[str]
    allowed_tools: list[str]
    forbidden_actions: list[str]
    uses_llm: bool
    timeout_seconds: int
    max_retries: int


__all__ = [
    "AgentContractRead",
    "AgentExecutionRead",
    "CheckpointMetadataRead",
    "ShiftRecoveryStartRequest",
    "WorkflowEventRead",
    "WorkflowRunRead",
    "WorkflowStatus",
    "WorkflowTaskRead",
    "WorkflowTraceResponse",
]
