"""Application service orchestrating Milestone 4 LangGraph shift-recovery workflows."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from opentelemetry import trace
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.base import safe_error_summary
from app.agents.registry import get_agent_contract, list_registered_agent_contracts
from app.domain.scheduling import SolverMode
from app.infrastructure.config import Settings
from app.llm.gateway import LLMGateway
from app.models.base import utc_now
from app.models.workflow import AgentExecution, WorkflowEvent, WorkflowRun
from app.orchestration.checkpointer import (
    inspect_thread_checkpoint_with_saver,
    open_postgres_checkpointer,
)
from app.orchestration.shift_recovery_graph import BeforeNodeHook, build_shift_recovery_graph
from app.orchestration.state import ShiftRecoveryGraphState
from app.repositories.shift_repository import ShiftRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.workflow import (
    AgentContractRead,
    AgentExecutionRead,
    CheckpointMetadataRead,
    WorkflowEventRead,
    WorkflowRunRead,
    WorkflowTaskRead,
    WorkflowTraceResponse,
)
from app.services.errors import ConflictError, NotFoundError

tracer = trace.get_tracer("careops.workflows")


class WorkflowService:
    """Orchestrates persistent, agency-scoped LangGraph recovery workflows & audit traces."""

    def __init__(
        self,
        session: Session,
        *,
        settings: Settings | None = None,
        llm_gateway: LLMGateway | None = None,
        checkpointer: BaseCheckpointSaver[str] | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._llm = llm_gateway
        self._explicit_checkpointer = checkpointer
        self._repo = WorkflowRepository(session)
        self._shifts = ShiftRepository(session)

    def _resolve_postgres_url(self) -> str | None:
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            return bind.engine.url.render_as_string(hide_password=False)
        if self._settings is not None:
            raw = self._settings.database_url.get_secret_value()
            if raw.startswith("postgresql"):
                return raw
        return None

    @contextmanager
    def _checkpoint_context(
        self,
    ) -> Iterator[tuple[BaseCheckpointSaver[str], str]]:
        if self._explicit_checkpointer is not None:
            backend = (
                "memory" if isinstance(self._explicit_checkpointer, MemorySaver) else "postgres"
            )
            yield self._explicit_checkpointer, backend
            return

        pg_url = self._resolve_postgres_url()
        if pg_url is not None:
            with open_postgres_checkpointer(database_url=pg_url, setup=True) as saver:
                yield saver, "postgres"
            return

        yield MemorySaver(), "memory"

    def _build_gateway(self) -> LLMGateway | None:
        if self._llm is not None:
            return self._llm
        if self._settings is not None:
            return LLMGateway(settings=self._settings)
        return None

    def start_shift_recovery(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        actor_id: str,
        trigger_event_id: UUID | None = None,
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
        solver_mode: SolverMode = "ortools_cpsat",
        use_llm_monitor: bool = False,
        reason_hint: str | None = None,
        before_node_hook: BeforeNodeHook | None = None,
    ) -> WorkflowTraceResponse:
        """Start or idempotently replay a LangGraph Shift Recovery workflow for an agency shift."""
        shift = self._shifts.get_by_id(agency_id=agency_id, shift_id=shift_id)
        if shift is None:
            raise NotFoundError("Shift not found")

        clean_key = idempotency_key.strip() if idempotency_key else None
        if clean_key:
            existing = self._repo.get_by_idempotency_key(
                agency_id=agency_id,
                workflow_type="shift_recovery",
                idempotency_key=clean_key,
            )
            if existing is not None:
                if existing.shift_id != shift_id:
                    raise ConflictError(
                        "Idempotency-Key was already used for a different shift workflow"
                    )
                return self.get_workflow_trace(agency_id=agency_id, workflow_id=existing.id)

        wf_id = uuid4()
        thread_id = f"shift-recovery:{agency_id}:{wf_id}"
        initial_state: ShiftRecoveryGraphState = {
            "workflow_id": str(wf_id),
            "thread_id": thread_id,
            "agency_id": str(agency_id),
            "shift_id": str(shift_id),
            "trigger_event_id": str(trigger_event_id) if trigger_event_id else None,
            "correlation_id": correlation_id,
            "initiated_by": actor_id,
            "solver_mode": solver_mode,
            "use_llm_monitor": use_llm_monitor,
            "reason_hint": reason_hint,
            "current_node": "received",
            "workflow_status": "received",
            "recovery_required": False,
        }

        wf = WorkflowRun(
            id=wf_id,
            agency_id=agency_id,
            shift_id=shift_id,
            trigger_event_id=trigger_event_id,
            workflow_type="shift_recovery",
            status="received",
            current_node="received",
            thread_id=thread_id,
            idempotency_key=clean_key,
            correlation_id=correlation_id,
            initiated_by=actor_id,
            metadata_json={
                "solver_mode": solver_mode,
                "use_llm_monitor": use_llm_monitor,
            },
            state_snapshot_json=dict(initial_state),
            started_at=utc_now(),
        )
        try:
            self._repo.add_workflow(wf)
            self._repo.record_event(
                agency_id=agency_id,
                workflow_id=wf.id,
                event_type="workflow_started",
                from_state=None,
                to_state="received",
                node_name="received",
                summary=(
                    f"Started LangGraph shift recovery workflow for shift {shift.external_ref}."
                ),
                payload_json={"shift_id": str(shift_id), "solver_mode": solver_mode},
                correlation_id=correlation_id,
            )
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            if clean_key:
                replay = self._repo.get_by_idempotency_key(
                    agency_id=agency_id,
                    workflow_type="shift_recovery",
                    idempotency_key=clean_key,
                )
                if replay is not None:
                    return self.get_workflow_trace(agency_id=agency_id, workflow_id=replay.id)
            raise ConflictError("Duplicate workflow trigger detected") from exc

        return self._execute_graph(
            agency_id=agency_id,
            workflow_id=wf_id,
            initial_state=initial_state,
            before_node_hook=before_node_hook,
        )

    def _execute_graph(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        initial_state: ShiftRecoveryGraphState | None,
        before_node_hook: BeforeNodeHook | None = None,
    ) -> WorkflowTraceResponse:
        wf = self._repo.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if wf is None:
            raise NotFoundError("Workflow not found")
        thread_id = wf.thread_id
        # Close any read snapshot BEFORE PostgresSaver.setup() runs CREATE INDEX CONCURRENTLY.
        self._session.commit()

        with tracer.start_as_current_span("orchestration.shift_recovery") as span:
            span.set_attribute("workflow.id", str(workflow_id))
            span.set_attribute("workflow.thread_id", thread_id)
            span.set_attribute("agency.id", str(agency_id))

            with self._checkpoint_context() as (saver, _backend):
                graph = build_shift_recovery_graph(
                    session=self._session,
                    checkpointer=saver,
                    llm_gateway=self._build_gateway(),
                    before_node_hook=before_node_hook,
                )
                config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
                try:
                    graph.invoke(initial_state, config=config)
                except Exception as exc:
                    self._session.rollback()
                    self._record_workflow_failure(
                        agency_id=agency_id,
                        workflow_id=workflow_id,
                        exc=exc,
                    )
                    raise

                checkpoint_meta = inspect_thread_checkpoint_with_saver(
                    saver=saver,
                    backend=_backend,
                    thread_id=thread_id,
                )

        return self._build_trace_response(
            agency_id=agency_id,
            workflow_id=workflow_id,
            checkpoint_meta=checkpoint_meta,
        )

    def resume_from_checkpoint(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        before_node_hook: BeforeNodeHook | None = None,
    ) -> WorkflowTraceResponse:
        """Resume an interrupted LangGraph shift-recovery workflow from its durable checkpoint."""
        wf = self._repo.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if wf is None:
            raise NotFoundError("Workflow not found")
        if wf.status in ("proposal_ready", "no_recovery_needed", "no_candidates", "cancelled"):
            return self.get_workflow_trace(agency_id=agency_id, workflow_id=workflow_id)

        return self._execute_graph(
            agency_id=agency_id,
            workflow_id=workflow_id,
            initial_state=None,
            before_node_hook=before_node_hook,
        )

    def _record_workflow_failure(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        exc: Exception,
    ) -> None:
        wf = self._repo.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if wf is None:
            return
        prev = wf.status
        wf.status = "failed_retryable"
        wf.error_code = type(exc).__name__[:64]
        wf.error_message = safe_error_summary(exc)
        self._repo.record_event(
            agency_id=agency_id,
            workflow_id=workflow_id,
            event_type="workflow_failed",
            from_state=prev,
            to_state="failed_retryable",
            node_name=wf.current_node,
            summary=wf.error_message[:380],
            payload_json={"error_code": wf.error_code},
            correlation_id=wf.correlation_id,
        )
        self._session.commit()

    def trigger_recovery_for_cancellation(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        event_id: UUID,
        actor_id: str,
        correlation_id: str | None = None,
        reason: str | None = None,
        use_llm_monitor: bool = False,
    ) -> WorkflowTraceResponse:
        """Idempotently trigger or retrieve recovery workflow associated with a cancellation."""
        existing = self._repo.get_by_trigger_event_id(
            agency_id=agency_id,
            trigger_event_id=event_id,
        )
        if existing is not None:
            return self.get_workflow_trace(agency_id=agency_id, workflow_id=existing.id)

        return self.start_shift_recovery(
            agency_id=agency_id,
            shift_id=shift_id,
            actor_id=actor_id,
            trigger_event_id=event_id,
            idempotency_key=f"shift-cancel:{event_id}",
            correlation_id=correlation_id,
            solver_mode="ortools_cpsat",
            use_llm_monitor=use_llm_monitor,
            reason_hint=reason,
        )

    def get_workflow(self, *, agency_id: UUID, workflow_id: UUID) -> WorkflowRun:
        """Return a single agency-scoped workflow run or raise NotFoundError."""
        wf = self._repo.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if wf is None:
            raise NotFoundError("Workflow not found")
        return wf

    def list_workflows(
        self,
        *,
        agency_id: UUID,
        status: str | None = None,
        shift_id: UUID | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[WorkflowRun], int]:
        """List agency-scoped workflow runs with pagination and optional filters."""
        return self._repo.list_workflows(
            agency_id=agency_id,
            status=status,
            shift_id=shift_id,
            limit=limit,
            offset=offset,
        )

    def list_workflow_events(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[WorkflowEvent], int]:
        """List chronological workflow events scoped to an agency workflow."""
        self.get_workflow(agency_id=agency_id, workflow_id=workflow_id)
        return self._repo.list_events(
            agency_id=agency_id, workflow_id=workflow_id, limit=limit, offset=offset
        )

    def get_workflow_trace(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
    ) -> WorkflowTraceResponse:
        """Return full workflow trace including LangGraph checkpoint telemetry."""
        wf = self.get_workflow(agency_id=agency_id, workflow_id=workflow_id)
        thread_id = wf.thread_id
        self._session.commit()
        with self._checkpoint_context() as (saver, backend):
            checkpoint_meta = inspect_thread_checkpoint_with_saver(
                saver=saver,
                backend=backend,
                thread_id=thread_id,
            )
        return self._build_trace_response(
            agency_id=agency_id,
            workflow_id=workflow_id,
            checkpoint_meta=checkpoint_meta,
        )

    def _build_trace_response(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        checkpoint_meta: CheckpointMetadataRead,
    ) -> WorkflowTraceResponse:
        wf = self.get_workflow(agency_id=agency_id, workflow_id=workflow_id)
        tasks = self._repo.list_tasks(agency_id=agency_id, workflow_id=workflow_id)
        execs = self._repo.list_agent_executions_for_workflow(
            agency_id=agency_id, workflow_id=workflow_id
        )
        events, _ = self._repo.list_events(
            agency_id=agency_id, workflow_id=workflow_id, limit=200, offset=0
        )
        return WorkflowTraceResponse(
            workflow=WorkflowRunRead.model_validate(wf),
            tasks=[WorkflowTaskRead.model_validate(t) for t in tasks],
            agent_executions=[AgentExecutionRead.model_validate(e) for e in execs],
            events=[WorkflowEventRead.model_validate(ev) for ev in events],
            checkpoint=checkpoint_meta,
        )

    @staticmethod
    def list_agents() -> list[AgentContractRead]:
        """List static metadata for all registered Milestone 4 agents."""
        return [
            AgentContractRead(
                agent_id=c.agent_id,
                agent_name=c.agent_name,
                version=c.version,
                purpose=c.purpose,
                non_goals=list(c.non_goals),
                allowed_tools=list(c.allowed_tools),
                forbidden_actions=list(c.forbidden_actions),
                uses_llm=c.uses_llm,
                timeout_seconds=c.timeout_seconds,
                max_retries=c.max_retries,
            )
            for c in list_registered_agent_contracts()
        ]

    def list_agent_executions(
        self,
        *,
        agency_id: UUID,
        agent_id: str,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[AgentExecution], int]:
        """List paginated executions for a registered agent within caller `agency_id`."""
        contract = get_agent_contract(agent_id)
        if contract is None:
            raise NotFoundError(f"Agent '{agent_id}' not found")
        return self._repo.list_agent_executions_by_agent(
            agency_id=agency_id,
            agent_name=contract.agent_name,
            limit=limit,
            offset=offset,
        )
