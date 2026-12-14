"""Persistence repository for HTTP request idempotency records."""

from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.idempotency import IdempotencyRecord


class IdempotencyRepository:
    """Data access and concurrency locking for agency-scoped IdempotencyRecord rows."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def acquire_lock(self, *, agency_id: UUID, operation: str, idempotency_key: str) -> None:
        """Acquire a transaction-scoped PostgreSQL advisory lock when supported."""
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            lock_name = f"{agency_id}:{operation}:{idempotency_key}"
            self._session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_name))"),
                {"lock_name": lock_name},
            )

    def get_record(
        self, *, agency_id: UUID, operation: str, idempotency_key: str
    ) -> IdempotencyRecord | None:
        """Fetch an existing idempotency record for `(agency_id, operation, idempotency_key)`."""
        stmt = select(IdempotencyRecord).where(
            IdempotencyRecord.agency_id == agency_id,
            IdempotencyRecord.operation == operation,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
        return self._session.scalar(stmt)

    def save_record(
        self,
        *,
        agency_id: UUID,
        operation: str,
        idempotency_key: str,
        request_hash: str,
        status_code: int,
        response_json: dict[str, Any],
    ) -> IdempotencyRecord:
        """Persist a new idempotency replay record inside the active transaction."""
        record = IdempotencyRecord(
            agency_id=agency_id,
            operation=operation,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status_code=status_code,
            response_json=response_json,
        )
        self._session.add(record)
        self._session.flush()
        return record
