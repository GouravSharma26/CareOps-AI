"""Compliance Agent: deterministic 9-rule eligibility validator with fail-closed checks."""

from time import perf_counter
from uuid import UUID

from pydantic import BaseModel

from app.agents.base import (
    AgentContract,
    AgentExecutionMetadata,
    compute_canonical_input_hash,
    tracer,
)
from app.domain.scheduling import RetrievalBatch, ShiftComplianceSummary
from app.tools.scheduling_tools import BoundedSchedulingToolset


class ComplianceAgentInput(BaseModel):
    """Typed input schema for Compliance Agent."""

    agency_id: UUID
    shift_id: UUID
    retrieved_caregiver_ids: list[UUID]
    workflow_id: str | None = None
    correlation_id: str | None = None


class ComplianceAgentOutput(BaseModel):
    """Typed output schema recording deterministic compliance findings and evidence."""

    shift_id: UUID
    remaining_slots: int
    evaluated_count: int
    eligible_count: int
    eligible_caregiver_ids: list[UUID]
    rejected_by_rule: dict[str, int]
    unknown_by_rule: dict[str, int]
    uncovered_explanation: str | None
    evidence_refs: list[str]


class ComplianceAgent:
    """Applies the 9 deterministic hard constraints without LLM policy overrides."""

    CONTRACT = AgentContract(
        agent_id="compliance",
        agent_name="compliance",
        version="1.0.0",
        purpose=(
            "Validate active status, skills, credentials, availability, overlap, weekly-hour "
            "caps, regional reachability, and sequential travel feasibility deterministically."
        ),
        non_goals=(
            "Do not use an LLM to decide PASS/FAIL/UNKNOWN eligibility.",
            "Do not relax hard compliance invariants or ignore unknown records.",
        ),
        allowed_tools=("validate_shift_candidates",),
        forbidden_actions=(
            "override_failed_or_unknown_rule",
            "create_or_confirm_shift_assignment",
        ),
        uses_llm=False,
        timeout_seconds=10,
        max_retries=2,
    )

    PROMPT_VERSION = "compliance.deterministic.v1"

    def __init__(self, *, toolset: BoundedSchedulingToolset) -> None:
        self._toolset = toolset

    def run(
        self,
        agent_input: ComplianceAgentInput,
        *,
        retrieval_batch: RetrievalBatch,
    ) -> tuple[ComplianceAgentOutput, ShiftComplianceSummary, AgentExecutionMetadata]:
        """Validate retrieved candidates deterministically and return evidence-backed findings."""
        t0 = perf_counter()
        input_hash = compute_canonical_input_hash(agent_input)

        with tracer.start_as_current_span("agent.compliance") as span:
            span.set_attribute("agent.name", self.CONTRACT.agent_name)
            span.set_attribute("shift.id", str(agent_input.shift_id))

            summary = self._toolset.validate_shift_candidates(batch=retrieval_batch)
            eligible_ids = [c.caregiver_id for c in summary.candidates if c.eligible]

            ev_refs: list[str] = [f"shift:{summary.shift_id}"]
            for cand in summary.candidates[:25]:
                for check in cand.rule_checks:
                    if check.evidence_ref and check.evidence_ref not in ev_refs:
                        ev_refs.append(check.evidence_ref)

            output = ComplianceAgentOutput(
                shift_id=summary.shift_id,
                remaining_slots=summary.remaining_slots,
                evaluated_count=summary.evaluated_count,
                eligible_count=summary.eligible_count,
                eligible_caregiver_ids=eligible_ids,
                rejected_by_rule=dict(summary.rejected_by_rule),
                unknown_by_rule=dict(summary.unknown_by_rule),
                uncovered_explanation=summary.uncovered_explanation,
                evidence_refs=ev_refs[:50],
            )
            latency_ms = round((perf_counter() - t0) * 1000.0, 3)
            meta = AgentExecutionMetadata(
                agent_name=self.CONTRACT.agent_name,
                agent_version=self.CONTRACT.version,
                model_provider="deterministic",
                model_name="deterministic-compliance-v1",
                prompt_version=self.PROMPT_VERSION,
                input_hash=input_hash,
                output_payload=output.model_dump(mode="json"),
                status="completed",
                latency_ms=latency_ms,
            )
            return output, summary, meta
