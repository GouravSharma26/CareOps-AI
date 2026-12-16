"""Static registry of bounded Milestone 4 CareOps AI agent contracts."""

from app.agents.base import AgentContract
from app.agents.caregiver_matching import CaregiverMatchingAgent
from app.agents.communication import CommunicationAgent
from app.agents.compliance import ComplianceAgent
from app.agents.scheduling_optimizer import SchedulingOptimizationAgent
from app.agents.shift_monitor import ShiftMonitorAgent

REGISTERED_AGENTS: tuple[AgentContract, ...] = (
    ShiftMonitorAgent.CONTRACT,
    CaregiverMatchingAgent.CONTRACT,
    ComplianceAgent.CONTRACT,
    SchedulingOptimizationAgent.CONTRACT,
    CommunicationAgent.CONTRACT,
)

_BY_ID: dict[str, AgentContract] = {c.agent_id: c for c in REGISTERED_AGENTS}


def list_registered_agent_contracts() -> list[AgentContract]:
    """Return all registered agent contracts in execution order."""
    return list(REGISTERED_AGENTS)


def get_agent_contract(agent_id: str) -> AgentContract | None:
    """Lookup one registered agent contract by `agent_id`."""
    return _BY_ID.get(agent_id)
