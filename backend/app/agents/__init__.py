"""Milestone 4 bounded specialized agents and contract registry."""

from app.agents.base import (
    AgentContract,
    AgentExecutionMetadata,
    compute_canonical_input_hash,
)
from app.agents.caregiver_matching import (
    CaregiverMatchingAgent,
    CaregiverMatchingInput,
    CaregiverMatchingOutput,
)
from app.agents.communication import (
    CommunicationAgent,
    OfferDraftInput,
    OfferDraftOutput,
    ResponseClassificationInput,
    ResponseClassificationOutput,
)
from app.agents.compliance import (
    ComplianceAgent,
    ComplianceAgentInput,
    ComplianceAgentOutput,
)
from app.agents.registry import get_agent_contract, list_registered_agent_contracts
from app.agents.scheduling_optimizer import (
    SchedulingOptimizationAgent,
    SchedulingOptimizerInput,
    SchedulingOptimizerOutput,
)
from app.agents.shift_monitor import (
    ShiftMonitorAgent,
    ShiftMonitorInput,
    ShiftMonitorLlmAssessment,
    ShiftMonitorOutput,
)

__all__ = [
    "AgentContract",
    "AgentExecutionMetadata",
    "CaregiverMatchingAgent",
    "CaregiverMatchingInput",
    "CaregiverMatchingOutput",
    "CommunicationAgent",
    "ComplianceAgent",
    "ComplianceAgentInput",
    "ComplianceAgentOutput",
    "OfferDraftInput",
    "OfferDraftOutput",
    "ResponseClassificationInput",
    "ResponseClassificationOutput",
    "SchedulingOptimizationAgent",
    "SchedulingOptimizerInput",
    "SchedulingOptimizerOutput",
    "ShiftMonitorAgent",
    "ShiftMonitorInput",
    "ShiftMonitorLlmAssessment",
    "ShiftMonitorOutput",
    "compute_canonical_input_hash",
    "get_agent_contract",
    "list_registered_agent_contracts",
]
