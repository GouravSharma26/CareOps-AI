"""Agency-scoped repository for WorkflowRun, WorkflowTask, AgentExecution, and events."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.base import utc_now
from app.models.workflow import (
    AgentExecution,
    WorkflowEvent,
    WorkflowOutbox,
    WorkflowRun,
    WorkflowTask,
)


class WorkflowRepository:
    """Data-access layer for durable workflow state and audit traces (strictly agency-scoped)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, agency_id: UUID, workflow_id: UUID) -> WorkflowRun | None:
        """Return a workflow scoped to `agency_id`."""
        return self._session.scalar(
            select(WorkflowRun).where(
                WorkflowRun.id == workflow_id,
                WorkflowRun.agency_id == agency_id,
            )
        )

    def get_by_idempotency_key(
        self,
        *,
        agency_id: UUID,
        workflow_type: str,
        idempotency_key: str,
    ) -> WorkflowRun | None:
        """Return an existing workflow matching `(agency_id, workflow_type, idempotency_key)`."""
        return self._session.scalar(
            select(WorkflowRun).where(
                WorkflowRun.agency_id == agency_id,
                WorkflowRun.workflow_type == workflow_type,
                WorkflowRun.idempotency_key == idempotency_key,
            )
        )

    def get_by_trigger_event_id(
        self,
        *,
        agency_id: UUID,
        trigger_event_id: UUID,
    ) -> WorkflowRun | None:
        """Return workflow triggered by a specific shift event within the agency."""
        return self._session.scalar(
            select(WorkflowRun)
            .where(
                WorkflowRun.agency_id == agency_id,
                WorkflowRun.trigger_event_id == trigger_event_id,
            )
            .order_by(WorkflowRun.created_at.desc())
        )

    def list_workflows(
        self,
        *,
        agency_id: UUID,
        status: str | None = None,
        shift_id: UUID | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[WorkflowRun], int]:
        """List paginated workflows scoped to `agency_id`."""
        filters = [WorkflowRun.agency_id == agency_id]
        if status is not None:
            filters.append(WorkflowRun.status == status)
        if shift_id is not None:
            filters.append(WorkflowRun.shift_id == shift_id)

        total = int(
            self._session.scalar(select(func.count()).select_from(WorkflowRun).where(*filters)) or 0
        )
        rows = list(
            self._session.scalars(
                select(WorkflowRun)
                .where(*filters)
                .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return rows, total

    def add_workflow(self, workflow: WorkflowRun) -> WorkflowRun:
        """Persist a new `WorkflowRun` row."""
        self._session.add(workflow)
        self._session.flush()
        return workflow

    def add_task(self, task: WorkflowTask) -> WorkflowTask:
        """Persist a new `WorkflowTask` row."""
        self._session.add(task)
        self._session.flush()
        return task

    def add_agent_execution(self, execution: AgentExecution) -> AgentExecution:
        """Persist a new `AgentExecution` trace row."""
        self._session.add(execution)
        self._session.flush()
        return execution

    def next_event_sequence(self, *, agency_id: UUID, workflow_id: UUID) -> int:
        """Compute next strictly monotonic `sequence_no` for a workflow timeline."""
        current = self._session.scalar(
            select(func.max(WorkflowEvent.sequence_no)).where(
                WorkflowEvent.agency_id == agency_id,
                WorkflowEvent.workflow_id == workflow_id,
            )
        )
        return int(current or 0) + 1

    def record_event(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        event_type: str,
        from_state: str | None,
        to_state: str,
        node_name: str,
        summary: str,
        payload_json: dict[str, Any] | None = None,
        correlation_id: str | None = None,
        created_at: datetime | None = None,
    ) -> WorkflowEvent:
        """Append a chronological `WorkflowEvent` row (insert-only helper)."""
        seq = self.next_event_sequence(agency_id=agency_id, workflow_id=workflow_id)
        event = WorkflowEvent(
            agency_id=agency_id,
            workflow_id=workflow_id,
            sequence_no=seq,
            event_type=event_type,
            from_state=from_state,
            to_state=to_state,
            node_name=node_name,
            summary=summary[:400],
            payload_json=dict(payload_json or {}),
            correlation_id=correlation_id,
            **({"created_at": created_at} if created_at is not None else {}),
        )
        self._session.add(event)
        self._session.flush()
        return event

    def list_tasks(self, *, agency_id: UUID, workflow_id: UUID) -> list[WorkflowTask]:
        """Return tasks for a workflow in execution order."""
        return list(
            self._session.scalars(
                select(WorkflowTask)
                .where(
                    WorkflowTask.agency_id == agency_id,
                    WorkflowTask.workflow_id == workflow_id,
                )
                .order_by(WorkflowTask.started_at.asc(), WorkflowTask.id.asc())
            ).all()
        )

    def list_agent_executions_for_workflow(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
    ) -> list[AgentExecution]:
        """Return agent execution records for a workflow chronologically."""
        return list(
            self._session.scalars(
                select(AgentExecution)
                .where(
                    AgentExecution.agency_id == agency_id,
                    AgentExecution.workflow_id == workflow_id,
                )
                .order_by(AgentExecution.created_at.asc(), AgentExecution.id.asc())
            ).all()
        )

    def list_agent_executions_by_agent(
        self,
        *,
        agency_id: UUID,
        agent_name: str,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[AgentExecution], int]:
        """List paginated executions for a specific agent scoped to `agency_id`."""
        filters = [
            AgentExecution.agency_id == agency_id,
            AgentExecution.agent_name == agent_name,
        ]
        total = int(
            self._session.scalar(select(func.count()).select_from(AgentExecution).where(*filters))
            or 0
        )
        rows = list(
            self._session.scalars(
                select(AgentExecution)
                .where(*filters)
                .order_by(AgentExecution.created_at.desc(), AgentExecution.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return rows, total

    def list_events(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[WorkflowEvent], int]:
        """Return paginated chronological transition events for a workflow."""
        filters = [
            WorkflowEvent.agency_id == agency_id,
            WorkflowEvent.workflow_id == workflow_id,
        ]
        total = int(
            self._session.scalar(select(func.count()).select_from(WorkflowEvent).where(*filters))
            or 0
        )
        rows = list(
            self._session.scalars(
                select(WorkflowEvent)
                .where(*filters)
                .order_by(WorkflowEvent.sequence_no.asc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return rows, total

    def get_completed_task(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        node_name: str,
    ) -> WorkflowTask | None:
        """Return the already-completed durable task for `(workflow_id, node_name)` if present."""
        return self._session.scalar(
            select(WorkflowTask).where(
                WorkflowTask.agency_id == agency_id,
                WorkflowTask.workflow_id == workflow_id,
                WorkflowTask.node_name == node_name,
                WorkflowTask.status == "completed",
            )
        )

    def next_task_attempt(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        node_name: str,
    ) -> int:
        """Compute next strictly monotonic `attempt_count` for `(workflow_id, node_name)`."""
        current = self._session.scalar(
            select(func.max(WorkflowTask.attempt_count)).where(
                WorkflowTask.agency_id == agency_id,
                WorkflowTask.workflow_id == workflow_id,
                WorkflowTask.node_name == node_name,
            )
        )
        return int(current or 0) + 1

    def close_stale_running_tasks(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        error_code: str,
        error_summary: str,
    ) -> int:
        """Transition any stranded `running` tasks to `failed` before starting recovery."""
        now = utc_now()
        result = self._session.execute(
            update(WorkflowTask)
            .where(
                WorkflowTask.agency_id == agency_id,
                WorkflowTask.workflow_id == workflow_id,
                WorkflowTask.status == "running",
            )
            .values(
                status="failed",
                error_code=error_code[:64],
                error_summary=error_summary[:500],
                completed_at=now,
            )
        )
        self._session.flush()
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    def mark_task_failed(
        self,
        *,
        agency_id: UUID,
        task_id: UUID,
        error_code: str,
        error_summary: str,
    ) -> None:
        """Persist failure metadata onto a specific `WorkflowTask` row."""
        now = utc_now()
        self._session.execute(
            update(WorkflowTask)
            .where(
                WorkflowTask.id == task_id,
                WorkflowTask.agency_id == agency_id,
            )
            .values(
                status="failed",
                error_code=error_code[:64],
                error_summary=error_summary[:500],
                completed_at=now,
            )
        )
        self._session.flush()

    def add_outbox(self, item: WorkflowOutbox) -> WorkflowOutbox:
        """Persist a new durable `WorkflowOutbox` row inside the active transaction."""
        self._session.add(item)
        self._session.flush()
        return item

    def get_outbox_by_trigger_event(
        self,
        *,
        agency_id: UUID,
        trigger_event_id: UUID,
    ) -> WorkflowOutbox | None:
        """Look up an outbox recovery request by `(agency_id, trigger_event_id)`."""
        return self._session.scalar(
            select(WorkflowOutbox).where(
                WorkflowOutbox.agency_id == agency_id,
                WorkflowOutbox.trigger_event_id == trigger_event_id,
            )
        )
