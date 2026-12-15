"""Scheduling Optimization Agent: computes and persists coordinator-reviewable proposals."""

from time import perf_counter
from uuid import UUID

from pydantic import BaseModel

from app.agents.base import (
    AgentContract,
    AgentExecutionMetadata,
    compute_canonical_input_hash,
    tracer,
)
from app.domain.scheduling import SolverMode
from app.tools.scheduling_tools import BoundedSchedulingToolset


class SchedulingOptimizerInput(BaseModel):
    """Typed input schema for Scheduling Optimization Agent."""

    agency_id: UUID
    shift_id: UUID
    actor_id: str
    solver_mode: SolverMode = "ortools_cpsat"
    eligible_count: int
    workflow_id: str | None = None
    correlation_id: str | None = None


class SchedulingOptimizerOutput(BaseModel):
    """Typed output schema summarizing persisted proposal without auto-confirming."""

    recommendation_id: UUID | None
    shift_id: UUID
    solver_mode: str
    solver_termination_status: str
    coverage_outcome: str
    recommendation_status: str
    required_slots: int
    filled_slots: int
    selected_caregiver_ids: list[UUID]
    objective_value: int | None
    explanation_summary: str
    infeasibility_reason: str | None
    scheduling_policy_fingerprint: str
    evidence_refs: list[str]


class SchedulingOptimizationAgent:
    """Runs OR-Tools CP-SAT or Greedy baseline to persist a proposal-only recommendation."""

    CONTRACT = AgentContract(
        agent_id="scheduling_optimizer",
        agent_name="scheduling_optimizer",
        version="1.0.0",
        purpose=(
            "Compute optimal or feasible coordinator-reviewable staffing proposals from "
            "deterministic eligible candidates using OR-Tools CP-SAT or Greedy baseline."
        ),
        non_goals=(
            "Do not auto-confirm ShiftAssignment rows.",
            "Do not relax hard compliance constraints or bypass human approval.",
        ),
        allowed_tools=("generate_shift_proposal",),
        forbidden_actions=(
            "create_or_confirm_shift_assignment",
            "relax_hard_constraints",
        ),
        uses_llm=False,
        timeout_seconds=15,
        max_retries=1,
    )

    PROMPT_VERSION = "scheduling_optimizer.cpsat.v1"

    def __init__(self, *, toolset: BoundedSchedulingToolset) -> None:
        self._toolset = toolset

    def run(
        self,
        agent_input: SchedulingOptimizerInput,
    ) -> tuple[SchedulingOptimizerOutput, AgentExecutionMetadata]:
        """Run bounded solver tool to persist a proposal-only `SchedulingRecommendation`."""
        t0 = perf_counter()
        input_hash = compute_canonical_input_hash(agent_input)

        with tracer.start_as_current_span("agent.scheduling_optimizer") as span:
            span.set_attribute("agent.name", self.CONTRACT.agent_name)
            span.set_attribute("shift.id", str(agent_input.shift_id))
            span.set_attribute("solver.mode", agent_input.solver_mode)

            wf_uuid = UUID(agent_input.workflow_id) if agent_input.workflow_id else None
            rec = self._toolset.generate_shift_proposal(
                agency_id=agent_input.agency_id,
                shift_id=agent_input.shift_id,
                actor_id=agent_input.actor_id,
                solver_mode=agent_input.solver_mode,
                persist=True,
                source_workflow_id=wf_uuid,
            )
            selected_ids = [
                UUID(str(item["caregiver_id"]))
                for item in rec.recommendations_json.get("selected_allocations", [])
                if isinstance(item, dict) and item.get("caregiver_id")
            ]
            evidence_refs = [f"shift:{rec.shift_id}"]
            if rec.id is not None:
                evidence_refs.append(f"recommendation:{rec.id}")
            evidence_refs.extend(f"caregiver:{cid}" for cid in selected_ids)

            output = SchedulingOptimizerOutput(
                recommendation_id=rec.id,
                shift_id=rec.shift_id,
                solver_mode=rec.solver_mode,
                solver_termination_status=rec.solver_termination_status,
                coverage_outcome=rec.coverage_outcome,
                recommendation_status=rec.status,
                required_slots=rec.required_slots,
                filled_slots=rec.filled_slots,
                selected_caregiver_ids=selected_ids,
                objective_value=rec.objective_value,
                explanation_summary=rec.explanation_summary,
                infeasibility_reason=rec.infeasibility_reason,
                scheduling_policy_fingerprint=rec.scheduling_policy_fingerprint,
                evidence_refs=evidence_refs,
            )

            latency_ms = round((perf_counter() - t0) * 1000.0, 3)
            model_name = (
                "ortools-cpsat-two-pass-v1"
                if rec.solver_mode == "ortools_cpsat"
                else "greedy-baseline-v1"
            )
            meta = AgentExecutionMetadata(
                agent_name=self.CONTRACT.agent_name,
                agent_version=self.CONTRACT.version,
                model_provider="deterministic",
                model_name=model_name,
                prompt_version=self.PROMPT_VERSION,
                input_hash=input_hash,
                output_payload=output.model_dump(mode="json"),
                status="completed",
                latency_ms=latency_ms,
            )
            return output, meta
