"""Caregiver Matching Agent: retrieves agency-scoped candidate snapshots with pre-filter stats."""

from time import perf_counter
from uuid import UUID

from pydantic import BaseModel

from app.agents.base import (
    AgentContract,
    AgentExecutionMetadata,
    compute_canonical_input_hash,
    tracer,
)
from app.domain.scheduling import RetrievalBatch
from app.tools.scheduling_tools import BoundedSchedulingToolset


class CaregiverMatchingInput(BaseModel):
    """Typed input schema for Caregiver Matching Agent."""

    agency_id: UUID
    shift_id: UUID
    workflow_id: str | None = None
    correlation_id: str | None = None


class CaregiverMatchingOutput(BaseModel):
    """Typed output schema summarizing retrieved candidate shortlist and evidence."""

    shift_id: UUID
    total_agency_caregivers: int
    retrieved_count: int
    retrieved_caregiver_ids: list[UUID]
    excluded_by_pre_filter: dict[str, int]
    retrieval_ms: float
    evidence_refs: list[str]


class CaregiverMatchingAgent:
    """Retrieves potentially suitable agency caregivers using PostgreSQL SQL coarse filters."""

    CONTRACT = AgentContract(
        agent_id="caregiver_matching",
        agent_name="caregiver_matching",
        version="1.0.0",
        purpose=(
            "Retrieve active agency-scoped caregiver candidates and availability/credential "
            "snapshots for a target shift."
        ),
        non_goals=(
            "Do not mark unverified or missing credentials eligible.",
            "Do not select or commit final shift assignments.",
        ),
        allowed_tools=("retrieve_shift_candidates",),
        forbidden_actions=(
            "create_or_confirm_shift_assignment",
            "override_compliance_rules",
            "query_other_agencies",
        ),
        uses_llm=False,
        timeout_seconds=10,
        max_retries=2,
    )

    PROMPT_VERSION = "caregiver_matching.deterministic.v1"

    def __init__(self, *, toolset: BoundedSchedulingToolset) -> None:
        self._toolset = toolset

    def run(
        self,
        agent_input: CaregiverMatchingInput,
    ) -> tuple[CaregiverMatchingOutput, RetrievalBatch, AgentExecutionMetadata]:
        """Run agency-scoped SQL candidate retrieval and emit trace metadata."""
        t0 = perf_counter()
        input_hash = compute_canonical_input_hash(agent_input)

        with tracer.start_as_current_span("agent.caregiver_matching") as span:
            span.set_attribute("agent.name", self.CONTRACT.agent_name)
            span.set_attribute("shift.id", str(agent_input.shift_id))

            batch = self._toolset.retrieve_shift_candidates(
                agency_id=agent_input.agency_id,
                shift_id=agent_input.shift_id,
            )
            cg_ids = [c.caregiver_id for c in batch.retrieved_candidates]
            output = CaregiverMatchingOutput(
                shift_id=batch.shift.shift_id,
                total_agency_caregivers=batch.total_agency_caregivers,
                retrieved_count=len(batch.retrieved_candidates),
                retrieved_caregiver_ids=cg_ids,
                excluded_by_pre_filter=dict(batch.excluded_by_pre_filter),
                retrieval_ms=batch.retrieval_ms,
                evidence_refs=[
                    f"shift:{batch.shift.shift_id}",
                    *[f"caregiver:{cid}" for cid in cg_ids[:25]],
                ],
            )
            latency_ms = round((perf_counter() - t0) * 1000.0, 3)
            meta = AgentExecutionMetadata(
                agent_name=self.CONTRACT.agent_name,
                agent_version=self.CONTRACT.version,
                model_provider="deterministic",
                model_name="postgresql-coarse-retrieval-v1",
                prompt_version=self.PROMPT_VERSION,
                input_hash=input_hash,
                output_payload=output.model_dump(mode="json"),
                status="completed",
                latency_ms=latency_ms,
            )
            return output, batch, meta
