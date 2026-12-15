"""Typed LangGraph state schema for the Milestone 4 Shift Recovery workflow."""

from typing import Any, TypedDict


class ShiftRecoveryGraphState(TypedDict, total=False):
    """Serializable LangGraph state persisted cleanly by PostgresSaver/MemorySaver."""

    workflow_id: str
    thread_id: str
    agency_id: str
    shift_id: str
    trigger_event_id: str | None
    correlation_id: str | None
    initiated_by: str
    solver_mode: str
    use_llm_monitor: bool
    reason_category: str | None

    current_node: str
    workflow_status: str
    recovery_required: bool

    shift_monitor_output: dict[str, Any]
    matching_output: dict[str, Any]
    compliance_output: dict[str, Any]
    optimizer_output: dict[str, Any]

    recommendation_id: str | None
    error_code: str | None
    error_message: str | None
