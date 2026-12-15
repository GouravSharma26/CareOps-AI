"""LangGraph StateGraph implementing idempotent, checkpointed Milestone 4 Shift Recovery."""

from collections.abc import Callable
from typing import Any, cast
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy.orm import Session

from app.agents.base import AgentExecutionMetadata, safe_error_summary, tracer
from app.agents.caregiver_matching import CaregiverMatchingAgent, CaregiverMatchingInput
from app.agents.compliance import ComplianceAgent, ComplianceAgentInput
from app.agents.scheduling_optimizer import (
    SchedulingOptimizationAgent,
    SchedulingOptimizerInput,
)
from app.agents.shift_monitor import (
    CancellationReasonCategory,
    ShiftMonitorAgent,
    ShiftMonitorInput,
)
from app.domain.scheduling import RetrievalBatch, SolverMode
from app.llm.gateway import LLMGateway
from app.models.base import utc_now
from app.models.workflow import AgentExecution, WorkflowRun, WorkflowTask
from app.orchestration.state import ShiftRecoveryGraphState
from app.repositories.workflow_repository import WorkflowRepository
from app.tools.scheduling_tools import BoundedSchedulingToolset

BeforeNodeHook = Callable[[str, ShiftRecoveryGraphState], None]

_TERMINAL_NODE_STATUSES = frozenset(
    {"proposal_ready", "no_recovery_needed", "no_candidates", "infeasible"}
)


def build_shift_recovery_graph(
    *,
    session: Session,
    checkpointer: BaseCheckpointSaver[str],
    llm_gateway: LLMGateway | None = None,
    before_node_hook: BeforeNodeHook | None = None,
) -> CompiledStateGraph[ShiftRecoveryGraphState, None, ShiftRecoveryGraphState, Any]:
    """Compile the persistent LangGraph Shift Recovery workflow with per-node idempotency."""
    toolset = BoundedSchedulingToolset(session)
    repo = WorkflowRepository(session)

    monitor_agent = ShiftMonitorAgent(toolset=toolset, llm_gateway=llm_gateway)
    matching_agent = CaregiverMatchingAgent(toolset=toolset)
    compliance_agent = ComplianceAgent(toolset=toolset)
    optimizer_agent = SchedulingOptimizationAgent(toolset=toolset)

    # Request-scoped batch cache avoids duplicate SQL retrieval when running straight through,
    # while still allowing seamless resumption if a resumed node misses the cache.
    batch_cache: dict[UUID, RetrievalBatch] = {}

    def _try_replay_completed_node(
        state: ShiftRecoveryGraphState,
        *,
        node_name: str,
    ) -> ShiftRecoveryGraphState | None:
        wf_id = UUID(state["workflow_id"])
        agency_id = UUID(state["agency_id"])
        completed_task = repo.get_completed_task(
            agency_id=agency_id,
            workflow_id=wf_id,
            node_name=node_name,
        )
        if completed_task is None or completed_task.result_json is None:
            return None

        # Restore persisted idempotent node result cleanly without repeating side effects.
        restored = cast(ShiftRecoveryGraphState, dict(completed_task.result_json))
        wf = repo.get_by_id(agency_id=agency_id, workflow_id=wf_id)
        if wf is not None:
            next_status = str(restored.get("workflow_status", wf.status))
            rec_id_str = restored.get("recommendation_id")
            wf.current_node = node_name
            wf.status = next_status
            if rec_id_str:
                wf.recommendation_id = UUID(str(rec_id_str))
            if next_status in _TERMINAL_NODE_STATUSES:
                wf.completed_at = wf.completed_at or completed_task.completed_at or utc_now()
            wf.error_code = None
            wf.error_message = None
            wf.state_snapshot_json = {**wf.state_snapshot_json, **dict(restored)}
            session.commit()
        return restored

    def _begin_node(
        state: ShiftRecoveryGraphState,
        *,
        node_name: str,
        agent_id: str,
        running_status: str,
    ) -> tuple[WorkflowRun, WorkflowTask, str]:
        wf_id = UUID(state["workflow_id"])
        agency_id = UUID(state["agency_id"])
        repo.close_stale_running_tasks(
            agency_id=agency_id,
            workflow_id=wf_id,
            error_code="INTERRUPTED_BEFORE_COMPLETION",
            error_summary="Prior execution attempt was interrupted before task completion.",
        )

        wf = repo.get_by_id(agency_id=agency_id, workflow_id=wf_id)
        if wf is None:
            raise RuntimeError(f"Workflow {wf_id} disappeared mid-execution")

        prev_status = wf.status
        attempt_count = repo.next_task_attempt(
            agency_id=agency_id,
            workflow_id=wf_id,
            node_name=node_name,
        )
        wf.current_node = node_name
        wf.status = running_status
        task = repo.add_task(
            WorkflowTask(
                agency_id=agency_id,
                workflow_id=wf_id,
                node_name=node_name,
                agent_id=agent_id,
                status="running",
                attempt_count=attempt_count,
                idempotency_key=f"{wf_id}:{node_name}",
                input_ref=f"shift:{state['shift_id']}",
                started_at=utc_now(),
            )
        )
        session.commit()

        wf_live = repo.get_by_id(agency_id=agency_id, workflow_id=wf_id)
        task_live = session.get(WorkflowTask, task.id)
        if wf_live is None or task_live is None:
            raise RuntimeError(f"Workflow {wf_id} task {task.id} disappeared before execution")
        return wf_live, task_live, prev_status

    def _fail_node(
        *,
        agency_id: UUID,
        workflow_id: UUID,
        task_id: UUID,
        node_name: str,
        prev_status: str,
        exc: Exception,
    ) -> None:
        session.rollback()
        err_code = type(exc).__name__[:64]
        err_summary = safe_error_summary(exc)
        repo.mark_task_failed(
            agency_id=agency_id,
            task_id=task_id,
            error_code=err_code,
            error_summary=err_summary,
        )
        wf = repo.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if wf is not None:
            wf.current_node = node_name
            wf.status = "failed_retryable"
            wf.error_code = err_code
            wf.error_message = err_summary
            repo.record_event(
                agency_id=agency_id,
                workflow_id=workflow_id,
                event_type="node_failed",
                from_state=prev_status,
                to_state="failed_retryable",
                node_name=node_name,
                summary=err_summary[:380],
                payload_json={"error_code": err_code, "task_id": str(task_id)},
                correlation_id=wf.correlation_id,
            )
        session.commit()

    def _finish_node(
        *,
        wf: WorkflowRun,
        task: WorkflowTask,
        meta: AgentExecutionMetadata,
        prev_status: str,
        next_status: str,
        node_name: str,
        summary: str,
        output_ref: str | None,
        state_patch: dict[str, Any],
        is_terminal: bool = False,
        recommendation_id: UUID | None = None,
    ) -> None:
        now = utc_now()
        task.status = "completed"
        task.output_ref = output_ref
        task.result_json = dict(state_patch)
        task.error_code = None
        task.error_summary = None
        task.completed_at = now

        repo.add_agent_execution(
            AgentExecution(
                agency_id=wf.agency_id,
                workflow_id=wf.id,
                task_id=task.id,
                agent_name=meta.agent_name,
                agent_version=meta.agent_version,
                model_provider=meta.model_provider,
                model_name=meta.model_name,
                prompt_version=meta.prompt_version,
                input_hash=meta.input_hash,
                output_json=meta.output_payload,
                status=meta.status,
                latency_ms=meta.latency_ms,
                token_usage_json=dict(meta.token_usage),
                error_code=meta.error_code,
                created_at=now,
            )
        )

        wf.status = next_status
        wf.current_node = node_name
        wf.error_code = None
        wf.error_message = None
        if recommendation_id is not None:
            wf.recommendation_id = recommendation_id
        merged_snapshot = {**wf.state_snapshot_json, **state_patch}
        wf.state_snapshot_json = merged_snapshot
        if is_terminal:
            wf.completed_at = now

        repo.record_event(
            agency_id=wf.agency_id,
            workflow_id=wf.id,
            event_type="node_completed",
            from_state=prev_status,
            to_state=next_status,
            node_name=node_name,
            summary=summary,
            payload_json={
                "output_ref": output_ref,
                "agent_name": meta.agent_name,
                "attempt_count": task.attempt_count,
            },
            correlation_id=wf.correlation_id,
            created_at=now,
        )
        session.commit()

    def _node_shift_monitor(state: ShiftRecoveryGraphState) -> ShiftRecoveryGraphState:
        with tracer.start_as_current_span("orchestration.node.shift_monitor"):
            replayed = _try_replay_completed_node(state, node_name="shift_monitor")
            if replayed is not None:
                return replayed

            wf_id = UUID(state["workflow_id"])
            agency_id = UUID(state["agency_id"])
            wf, task, prev_status = _begin_node(
                state,
                node_name="shift_monitor",
                agent_id="shift_monitor",
                running_status="inspecting",
            )
            task_id = task.id
            try:
                if before_node_hook is not None:
                    before_node_hook("shift_monitor", state)
                trig = UUID(state["trigger_event_id"]) if state.get("trigger_event_id") else None
                reason_cat = cast(CancellationReasonCategory | None, state.get("reason_category"))
                out, meta = monitor_agent.run(
                    ShiftMonitorInput(
                        agency_id=agency_id,
                        shift_id=UUID(state["shift_id"]),
                        trigger_event_id=trig,
                        workflow_id=state["workflow_id"],
                        correlation_id=state.get("correlation_id"),
                        reason_category=reason_cat,
                        use_llm_monitor=bool(state.get("use_llm_monitor", False)),
                    )
                )
            except Exception as exc:
                _fail_node(
                    agency_id=agency_id,
                    workflow_id=wf_id,
                    task_id=task_id,
                    node_name="shift_monitor",
                    prev_status=prev_status,
                    exc=exc,
                )
                raise

            terminal = not out.recovery_required
            next_status = "no_recovery_needed" if terminal else "matching"
            out_dict = out.model_dump(mode="json")
            patch: ShiftRecoveryGraphState = {
                "current_node": "shift_monitor",
                "workflow_status": next_status,
                "recovery_required": out.recovery_required,
                "shift_monitor_output": out_dict,
            }
            _finish_node(
                wf=wf,
                task=task,
                meta=meta,
                prev_status=prev_status,
                next_status=next_status,
                node_name="shift_monitor",
                summary=out.summary,
                output_ref=f"shift:{out.shift_id}",
                state_patch=dict(patch),
                is_terminal=terminal,
            )
            return patch

    def _node_caregiver_matching(state: ShiftRecoveryGraphState) -> ShiftRecoveryGraphState:
        with tracer.start_as_current_span("orchestration.node.caregiver_matching"):
            replayed = _try_replay_completed_node(state, node_name="caregiver_matching")
            if replayed is not None:
                return replayed

            wf_id = UUID(state["workflow_id"])
            agency_id = UUID(state["agency_id"])
            wf, task, prev_status = _begin_node(
                state,
                node_name="caregiver_matching",
                agent_id="caregiver_matching",
                running_status="matching",
            )
            task_id = task.id
            try:
                if before_node_hook is not None:
                    before_node_hook("caregiver_matching", state)
                out, batch, meta = matching_agent.run(
                    CaregiverMatchingInput(
                        agency_id=agency_id,
                        shift_id=UUID(state["shift_id"]),
                        workflow_id=state["workflow_id"],
                        correlation_id=state.get("correlation_id"),
                    )
                )
            except Exception as exc:
                _fail_node(
                    agency_id=agency_id,
                    workflow_id=wf_id,
                    task_id=task_id,
                    node_name="caregiver_matching",
                    prev_status=prev_status,
                    exc=exc,
                )
                raise

            batch_cache[wf.id] = batch
            next_status = "validating"
            out_dict = out.model_dump(mode="json")
            patch: ShiftRecoveryGraphState = {
                "current_node": "caregiver_matching",
                "workflow_status": next_status,
                "matching_output": out_dict,
            }
            _finish_node(
                wf=wf,
                task=task,
                meta=meta,
                prev_status=prev_status,
                next_status=next_status,
                node_name="caregiver_matching",
                summary=(
                    f"Retrieved {out.retrieved_count} candidate(s) out of "
                    f"{out.total_agency_caregivers} agency caregivers."
                ),
                output_ref=f"candidates:{out.retrieved_count}",
                state_patch=dict(patch),
            )
            return patch

    def _node_compliance(state: ShiftRecoveryGraphState) -> ShiftRecoveryGraphState:
        with tracer.start_as_current_span("orchestration.node.compliance"):
            replayed = _try_replay_completed_node(state, node_name="compliance")
            if replayed is not None:
                return replayed

            wf_id = UUID(state["workflow_id"])
            agency_id = UUID(state["agency_id"])
            shift_id = UUID(state["shift_id"])
            wf, task, prev_status = _begin_node(
                state,
                node_name="compliance",
                agent_id="compliance",
                running_status="validating",
            )
            task_id = task.id
            try:
                if before_node_hook is not None:
                    before_node_hook("compliance", state)
                batch = batch_cache.get(wf.id)
                if batch is None:
                    batch = toolset.retrieve_shift_candidates(
                        agency_id=agency_id, shift_id=shift_id
                    )
                    batch_cache[wf.id] = batch

                matching_out = dict(state.get("matching_output") or {})
                retrieved_ids = [
                    UUID(str(cid)) for cid in matching_out.get("retrieved_caregiver_ids", [])
                ]
                out, _summary, meta = compliance_agent.run(
                    ComplianceAgentInput(
                        agency_id=agency_id,
                        shift_id=shift_id,
                        retrieved_caregiver_ids=retrieved_ids,
                        workflow_id=state["workflow_id"],
                        correlation_id=state.get("correlation_id"),
                    ),
                    retrieval_batch=batch,
                )
            except Exception as exc:
                _fail_node(
                    agency_id=agency_id,
                    workflow_id=wf_id,
                    task_id=task_id,
                    node_name="compliance",
                    prev_status=prev_status,
                    exc=exc,
                )
                raise

            next_status = "optimizing"
            out_dict = out.model_dump(mode="json")
            patch: ShiftRecoveryGraphState = {
                "current_node": "compliance",
                "workflow_status": next_status,
                "compliance_output": out_dict,
            }
            _finish_node(
                wf=wf,
                task=task,
                meta=meta,
                prev_status=prev_status,
                next_status=next_status,
                node_name="compliance",
                summary=(
                    f"Compliance validated {out.evaluated_count} candidate(s): "
                    f"{out.eligible_count} eligible."
                ),
                output_ref=f"eligible:{out.eligible_count}",
                state_patch=dict(patch),
            )
            return patch

    def _node_scheduling_optimizer(state: ShiftRecoveryGraphState) -> ShiftRecoveryGraphState:
        with tracer.start_as_current_span("orchestration.node.scheduling_optimizer"):
            replayed = _try_replay_completed_node(state, node_name="scheduling_optimizer")
            if replayed is not None:
                return replayed

            wf_id = UUID(state["workflow_id"])
            agency_id = UUID(state["agency_id"])
            wf, task, prev_status = _begin_node(
                state,
                node_name="scheduling_optimizer",
                agent_id="scheduling_optimizer",
                running_status="optimizing",
            )
            task_id = task.id
            try:
                if before_node_hook is not None:
                    before_node_hook("scheduling_optimizer", state)
                comp_out = dict(state.get("compliance_output") or {})
                eligible_count = int(comp_out.get("eligible_count", 0))
                solver_mode = cast(
                    SolverMode,
                    state.get("solver_mode", "ortools_cpsat") or "ortools_cpsat",
                )
                out, meta = optimizer_agent.run(
                    SchedulingOptimizerInput(
                        agency_id=agency_id,
                        shift_id=UUID(state["shift_id"]),
                        actor_id=state.get("initiated_by", "workflow:shift_recovery"),
                        solver_mode=solver_mode,
                        eligible_count=eligible_count,
                        workflow_id=state["workflow_id"],
                        correlation_id=state.get("correlation_id"),
                    )
                )
            except Exception as exc:
                _fail_node(
                    agency_id=agency_id,
                    workflow_id=wf_id,
                    task_id=task_id,
                    node_name="scheduling_optimizer",
                    prev_status=prev_status,
                    exc=exc,
                )
                raise

            # Re-fetch persistent ORM rows after SchedulingService's internal commit.
            wf_live = repo.get_by_id(agency_id=agency_id, workflow_id=wf_id)
            task_live = session.get(WorkflowTask, task_id)
            if wf_live is None or task_live is None:
                raise RuntimeError("Workflow state missing after recommendation persistence")

            if out.filled_slots > 0:
                next_status = "proposal_ready"
            elif eligible_count == 0:
                next_status = "no_candidates"
            else:
                next_status = "infeasible"

            out_dict = out.model_dump(mode="json")
            patch: ShiftRecoveryGraphState = {
                "current_node": "scheduling_optimizer",
                "workflow_status": next_status,
                "optimizer_output": out_dict,
                "recommendation_id": (
                    str(out.recommendation_id) if out.recommendation_id else None
                ),
            }
            _finish_node(
                wf=wf_live,
                task=task_live,
                meta=meta,
                prev_status=prev_status,
                next_status=next_status,
                node_name="scheduling_optimizer",
                summary=out.explanation_summary,
                output_ref=(
                    f"recommendation:{out.recommendation_id}"
                    if out.recommendation_id is not None
                    else f"shift:{out.shift_id}"
                ),
                state_patch=dict(patch),
                is_terminal=True,
                recommendation_id=out.recommendation_id,
            )
            return patch

    def _route_after_monitor(state: ShiftRecoveryGraphState) -> str:
        return "caregiver_matching" if state.get("recovery_required") else END

    builder: StateGraph[
        ShiftRecoveryGraphState, None, ShiftRecoveryGraphState, ShiftRecoveryGraphState
    ] = StateGraph(ShiftRecoveryGraphState)
    builder.add_node("shift_monitor", _node_shift_monitor)
    builder.add_node("caregiver_matching", _node_caregiver_matching)
    builder.add_node("compliance", _node_compliance)
    builder.add_node("scheduling_optimizer", _node_scheduling_optimizer)

    builder.add_edge(START, "shift_monitor")
    builder.add_conditional_edges(
        "shift_monitor",
        _route_after_monitor,
        {"caregiver_matching": "caregiver_matching", END: END},
    )
    builder.add_edge("caregiver_matching", "compliance")
    builder.add_edge("compliance", "scheduling_optimizer")
    builder.add_edge("scheduling_optimizer", END)

    return builder.compile(checkpointer=checkpointer)
