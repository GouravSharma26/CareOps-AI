"""Application service orchestrating reliable, idempotent LangGraph shift-recovery."""

import hashlib
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from opentelemetry import trace
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.base import safe_error_summary
from app.agents.registry import get_agent_contract, list_registered_agent_contracts
from app.agents.shift_monitor import categorize_cancellation_reason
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

TERMINAL_WORKFLOW_STATUSES = frozenset(
    {
        "proposal_ready",
        "no_recovery_needed",
        "no_candidates",
        "infeasible",
        "offer_drafted",
        "offer_pending",
        "clarification_pending",
        "response_received",
        "approval_pending",
        "all_offers_exhausted",
        "cancelled",
    }
)

_LOCK_GUARD = threading.Lock()
_PROCESS_LOCKS: dict[str, threading.Lock] = {}


def _get_process_lock(lock_name: str) -> threading.Lock:
    with _LOCK_GUARD:
        lock = _PROCESS_LOCKS.get(lock_name)
        if lock is None:
            lock = threading.Lock()
            _PROCESS_LOCKS[lock_name] = lock
        return lock


def _advisory_lock_key(lock_name: str) -> int:
    digest = hashlib.sha256(lock_name.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=False) & 0x7FFF_FFFF_FFFF_FFFF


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
    def _exclusive_lock(self, lock_name: str) -> Iterator[bool]:
        """Try non-blocking process + PostgreSQL session advisory lock for one resource."""
        proc_lock = _get_process_lock(lock_name)
        if not proc_lock.acquire(blocking=False):
            yield False
            return

        bind = self._session.get_bind()
        pg_conn = None
        lock_key = _advisory_lock_key(lock_name)
        pg_acquired = False
        try:
            if bind is not None and bind.dialect.name == "postgresql":
                pg_conn = bind.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
                pg_acquired = bool(
                    pg_conn.scalar(
                        text("SELECT pg_try_advisory_lock(:lock_key)"),
                        {"lock_key": lock_key},
                    )
                )
                if not pg_acquired:
                    yield False
                    return
            yield True
        finally:
            if pg_conn is not None:
                try:
                    if pg_acquired:
                        pg_conn.execute(
                            text("SELECT pg_advisory_unlock(:lock_key)"),
                            {"lock_key": lock_key},
                        )
                finally:
                    pg_conn.close()
            proc_lock.release()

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
                if existing.status in TERMINAL_WORKFLOW_STATUSES:
                    return self.get_workflow_trace(agency_id=agency_id, workflow_id=existing.id)
                return self._resume_or_return_busy(
                    agency_id=agency_id,
                    workflow_id=existing.id,
                    actor_id=actor_id,
                    raise_on_busy=False,
                    before_node_hook=before_node_hook,
                )

        if trigger_event_id is not None:
            existing_by_ev = self._repo.get_by_trigger_event_id(
                agency_id=agency_id,
                trigger_event_id=trigger_event_id,
            )
            if existing_by_ev is not None:
                if existing_by_ev.status in TERMINAL_WORKFLOW_STATUSES:
                    return self.get_workflow_trace(
                        agency_id=agency_id, workflow_id=existing_by_ev.id
                    )
                return self._resume_or_return_busy(
                    agency_id=agency_id,
                    workflow_id=existing_by_ev.id,
                    actor_id=actor_id,
                    raise_on_busy=False,
                    before_node_hook=before_node_hook,
                )

        reason_category = categorize_cancellation_reason(reason_hint)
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
            "reason_category": reason_category,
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
                "reason_category": reason_category,
            },
            state_snapshot_json=dict(initial_state),
            started_at=utc_now(),
        )
        try:
            self._repo.add_workflow(wf)
            if trigger_event_id is not None:
                outbox = self._repo.get_outbox_by_trigger_event(
                    agency_id=agency_id, trigger_event_id=trigger_event_id
                )
                if outbox is not None:
                    outbox.workflow_id = wf.id
                    outbox.status = "processing"
                    outbox.attempt_count += 1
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
                payload_json={
                    "shift_id": str(shift_id),
                    "solver_mode": solver_mode,
                    "reason_category": reason_category,
                },
                correlation_id=correlation_id,
            )
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            replay = None
            if trigger_event_id is not None:
                replay = self._repo.get_by_trigger_event_id(
                    agency_id=agency_id,
                    trigger_event_id=trigger_event_id,
                )
            if replay is None and clean_key:
                replay = self._repo.get_by_idempotency_key(
                    agency_id=agency_id,
                    workflow_type="shift_recovery",
                    idempotency_key=clean_key,
                )
            if replay is not None:
                return self._resume_or_return_busy(
                    agency_id=agency_id,
                    workflow_id=replay.id,
                    actor_id=actor_id,
                    raise_on_busy=False,
                    before_node_hook=before_node_hook,
                )
            raise ConflictError("Duplicate workflow trigger detected") from exc

        with self._exclusive_lock(f"workflow:{wf_id}") as acquired:
            if not acquired:
                return self.get_workflow_trace(agency_id=agency_id, workflow_id=wf_id)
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
                    final_state = graph.invoke(initial_state, config=config)
                except Exception as exc:
                    self._session.rollback()
                    self._record_workflow_failure(
                        agency_id=agency_id,
                        workflow_id=workflow_id,
                        exc=exc,
                    )
                    raise

                self._reconcile_workflow_from_final_state(
                    agency_id=agency_id,
                    workflow_id=workflow_id,
                    final_state=final_state if isinstance(final_state, dict) else None,
                )
                self._sync_outbox_terminal(agency_id=agency_id, workflow_id=workflow_id)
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

    def _resume_or_return_busy(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        actor_id: str,
        raise_on_busy: bool,
        before_node_hook: BeforeNodeHook | None = None,
    ) -> WorkflowTraceResponse:
        with self._exclusive_lock(f"workflow:{workflow_id}") as acquired:
            if not acquired:
                if raise_on_busy:
                    raise ConflictError(f"Workflow {workflow_id} execution is already in progress")
                return self.get_workflow_trace(agency_id=agency_id, workflow_id=workflow_id)

            wf = self.get_workflow(agency_id=agency_id, workflow_id=workflow_id)
            if wf.status in TERMINAL_WORKFLOW_STATUSES:
                self._sync_outbox_terminal(agency_id=agency_id, workflow_id=workflow_id)
                return self.get_workflow_trace(agency_id=agency_id, workflow_id=workflow_id)

            self._repo.close_stale_running_tasks(
                agency_id=agency_id,
                workflow_id=workflow_id,
                error_code="INTERRUPTED_BEFORE_COMPLETION",
                error_summary="Previous task left running and closed prior to checkpoint resume.",
            )
            prev_status = wf.status
            thread_id = wf.thread_id
            snapshot = cast(ShiftRecoveryGraphState, dict(wf.state_snapshot_json))
            if wf.trigger_event_id is not None:
                outbox = self._repo.get_outbox_by_trigger_event(
                    agency_id=agency_id,
                    trigger_event_id=wf.trigger_event_id,
                )
                if outbox is not None:
                    outbox.workflow_id = wf.id
                    outbox.status = "processing"
                    outbox.attempt_count += 1
            self._session.commit()

            with self._checkpoint_context() as (saver, _backend):
                cp_meta = inspect_thread_checkpoint_with_saver(
                    saver=saver,
                    backend=_backend,
                    thread_id=thread_id,
                )

            if cp_meta.checkpoint_count == 0:
                if prev_status != "received":
                    raise ConflictError(
                        f"Workflow {workflow_id} lacks a valid PostgreSQL checkpoint to resume from"
                    )
                resume_input: ShiftRecoveryGraphState | None = snapshot
            else:
                resume_input = None

            wf_live = self.get_workflow(agency_id=agency_id, workflow_id=workflow_id)
            self._repo.record_event(
                agency_id=agency_id,
                workflow_id=workflow_id,
                event_type="workflow_resumed",
                from_state=prev_status,
                to_state=wf_live.current_node,
                node_name=wf_live.current_node,
                summary=f"Resumed LangGraph shift recovery from checkpoint ({actor_id}).",
                payload_json={
                    "checkpoint_count": cp_meta.checkpoint_count,
                    "latest_checkpoint_id": cp_meta.latest_checkpoint_id,
                },
                correlation_id=wf_live.correlation_id,
            )
            self._session.commit()

            return self._execute_graph(
                agency_id=agency_id,
                workflow_id=workflow_id,
                initial_state=resume_input,
                before_node_hook=before_node_hook,
            )

    def resume_workflow(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        actor_id: str,
        before_node_hook: BeforeNodeHook | None = None,
    ) -> WorkflowTraceResponse:
        """Controlled recovery endpoint logic: reject terminal/concurrent runs and resume."""
        wf = self.get_workflow(agency_id=agency_id, workflow_id=workflow_id)
        if wf.status in TERMINAL_WORKFLOW_STATUSES:
            raise ConflictError(
                f"Workflow {workflow_id} is already in terminal status '{wf.status}' "
                "and cannot be resumed"
            )
        return self._resume_or_return_busy(
            agency_id=agency_id,
            workflow_id=workflow_id,
            actor_id=actor_id,
            raise_on_busy=True,
            before_node_hook=before_node_hook,
        )

    def resume_from_checkpoint(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        actor_id: str = "system:resume",
        before_node_hook: BeforeNodeHook | None = None,
    ) -> WorkflowTraceResponse:
        """Resume an interrupted LangGraph shift-recovery workflow from its durable checkpoint."""
        return self.resume_workflow(
            agency_id=agency_id,
            workflow_id=workflow_id,
            actor_id=actor_id,
            before_node_hook=before_node_hook,
        )

    def _reconcile_workflow_from_final_state(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        final_state: dict[str, Any] | None,
    ) -> None:
        """Sync WorkflowRun if LangGraph applied committed pending writes without re-invoking."""
        if not final_state:
            return
        wf = self._repo.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if wf is None:
            return
        resolved_status = str(final_state.get("workflow_status") or wf.status)
        resolved_node = str(final_state.get("current_node") or wf.current_node)
        rec_raw = final_state.get("recommendation_id")
        if wf.status != resolved_status or wf.error_code is not None:
            wf.status = resolved_status
            wf.current_node = resolved_node
            wf.error_code = None
            wf.error_message = None
            if rec_raw:
                wf.recommendation_id = UUID(str(rec_raw))
            if resolved_status in TERMINAL_WORKFLOW_STATUSES and wf.completed_at is None:
                wf.completed_at = utc_now()
            wf.state_snapshot_json = {**wf.state_snapshot_json, **final_state}
            self._session.commit()

    def _sync_outbox_terminal(self, *, agency_id: UUID, workflow_id: UUID) -> None:
        wf = self._repo.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if wf is None or wf.trigger_event_id is None:
            return
        outbox = self._repo.get_outbox_by_trigger_event(
            agency_id=agency_id,
            trigger_event_id=wf.trigger_event_id,
        )
        if outbox is None:
            return
        outbox.workflow_id = wf.id
        outbox.last_error_code = None
        outbox.last_error_message = None
        if wf.status == "no_recovery_needed":
            outbox.status = "no_recovery_needed"
            outbox.completed_at = wf.completed_at or utc_now()
        elif wf.status in TERMINAL_WORKFLOW_STATUSES:
            outbox.status = "completed"
            outbox.completed_at = wf.completed_at or utc_now()
        self._session.commit()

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
        err_code = type(exc).__name__[:64]
        err_summary = safe_error_summary(exc)
        wf.status = "failed_retryable"
        wf.error_code = err_code
        wf.error_message = err_summary
        if wf.trigger_event_id is not None:
            outbox = self._repo.get_outbox_by_trigger_event(
                agency_id=agency_id, trigger_event_id=wf.trigger_event_id
            )
            if outbox is not None:
                outbox.workflow_id = wf.id
                outbox.status = "failed_retryable"
                outbox.last_error_code = err_code
                outbox.last_error_message = err_summary
        self._repo.record_event(
            agency_id=agency_id,
            workflow_id=workflow_id,
            event_type="workflow_failed",
            from_state=prev,
            to_state="failed_retryable",
            node_name=wf.current_node,
            summary=err_summary[:380],
            payload_json={"error_code": err_code},
            correlation_id=wf.correlation_id,
        )
        self._session.commit()

    def process_cancellation_recovery(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        event_id: UUID,
        actor_id: str,
        correlation_id: str | None = None,
        reason: str | None = None,
        use_llm_monitor: bool = False,
        before_node_hook: BeforeNodeHook | None = None,
    ) -> WorkflowTraceResponse | None:
        """Execute, resume, or safely replay cancellation recovery backed by WorkflowOutbox."""
        outbox = self._repo.get_outbox_by_trigger_event(
            agency_id=agency_id,
            trigger_event_id=event_id,
        )
        existing_wf = self._repo.get_by_trigger_event_id(
            agency_id=agency_id,
            trigger_event_id=event_id,
        )
        if existing_wf is None and outbox is None:
            return None

        if existing_wf is not None:
            if existing_wf.status in TERMINAL_WORKFLOW_STATUSES:
                self._sync_outbox_terminal(agency_id=agency_id, workflow_id=existing_wf.id)
                return self.get_workflow_trace(agency_id=agency_id, workflow_id=existing_wf.id)
            return self._resume_or_return_busy(
                agency_id=agency_id,
                workflow_id=existing_wf.id,
                actor_id=actor_id,
                raise_on_busy=False,
                before_node_hook=before_node_hook,
            )

        reason_hint = reason
        if outbox is not None and reason_hint is None:
            reason_hint = str(outbox.payload_json.get("reason_category", ""))

        with self._exclusive_lock(f"outbox-event:{event_id}") as acquired:
            if not acquired:
                wf_race = self._repo.get_by_trigger_event_id(
                    agency_id=agency_id, trigger_event_id=event_id
                )
                if wf_race is not None:
                    return self.get_workflow_trace(agency_id=agency_id, workflow_id=wf_race.id)
                return None

            existing_after = self._repo.get_by_trigger_event_id(
                agency_id=agency_id, trigger_event_id=event_id
            )
            if existing_after is not None:
                if existing_after.status in TERMINAL_WORKFLOW_STATUSES:
                    self._sync_outbox_terminal(agency_id=agency_id, workflow_id=existing_after.id)
                    return self.get_workflow_trace(
                        agency_id=agency_id, workflow_id=existing_after.id
                    )
                return self._resume_or_return_busy(
                    agency_id=agency_id,
                    workflow_id=existing_after.id,
                    actor_id=actor_id,
                    raise_on_busy=False,
                    before_node_hook=before_node_hook,
                )

            return self.start_shift_recovery(
                agency_id=agency_id,
                shift_id=shift_id,
                actor_id=actor_id,
                trigger_event_id=event_id,
                idempotency_key=f"shift-cancel:{event_id}",
                correlation_id=correlation_id,
                solver_mode="ortools_cpsat",
                use_llm_monitor=use_llm_monitor,
                reason_hint=reason_hint,
                before_node_hook=before_node_hook,
            )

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
        """Backward-compatible wrapper invoking `process_cancellation_recovery` cleanly."""
        res = self.process_cancellation_recovery(
            agency_id=agency_id,
            shift_id=shift_id,
            event_id=event_id,
            actor_id=actor_id,
            correlation_id=correlation_id,
            reason=reason,
            use_llm_monitor=use_llm_monitor,
        )
        if res is not None:
            return res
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
