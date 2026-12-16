"""Agency-scoped repository for simulated Offer and CaregiverResponse records."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.offer import CaregiverResponse, Offer


class OfferRepository:
    """Data-access layer for Milestone 5 offer dispatch and simulated response tracking."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, agency_id: UUID, offer_id: UUID) -> Offer | None:
        """Fetch an offer strictly scoped to `agency_id`."""
        return self._session.scalar(
            select(Offer).where(
                Offer.id == offer_id,
                Offer.agency_id == agency_id,
            )
        )

    def get_by_id_for_update(self, *, agency_id: UUID, offer_id: UUID) -> Offer | None:
        """Fetch an offer with row lock inside the active database transaction."""
        stmt = select(Offer).where(Offer.id == offer_id, Offer.agency_id == agency_id)
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update()
        return self._session.scalar(stmt)

    def list_by_workflow(self, *, agency_id: UUID, workflow_id: UUID) -> list[Offer]:
        """List all offers created for `workflow_id` ordered by attempt number."""
        return list(
            self._session.scalars(
                select(Offer)
                .where(
                    Offer.agency_id == agency_id,
                    Offer.workflow_id == workflow_id,
                )
                .order_by(Offer.attempt_number.asc(), Offer.created_at.asc())
            ).all()
        )

    def get_active_pending_for_workflow(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
    ) -> Offer | None:
        """Return currently active drafted/sent_simulated offer for `workflow_id`, if any."""
        return self._session.scalar(
            select(Offer).where(
                Offer.agency_id == agency_id,
                Offer.workflow_id == workflow_id,
                Offer.status.in_(("drafted", "sent_simulated")),
            )
        )

    def get_accepted_for_workflow(self, *, agency_id: UUID, workflow_id: UUID) -> Offer | None:
        """Return accepted offer for `workflow_id`, if any."""
        return self._session.scalar(
            select(Offer).where(
                Offer.agency_id == agency_id,
                Offer.workflow_id == workflow_id,
                Offer.status == "accepted",
            )
        )

    def next_attempt_number(self, *, agency_id: UUID, workflow_id: UUID) -> int:
        """Return the next monotonic 1-based attempt number for `workflow_id`."""
        current_max = self._session.scalar(
            select(func.coalesce(func.max(Offer.attempt_number), 0)).where(
                Offer.agency_id == agency_id,
                Offer.workflow_id == workflow_id,
            )
        )
        return int(current_max or 0) + 1

    def get_response_by_offer_id(
        self,
        *,
        agency_id: UUID,
        offer_id: UUID,
    ) -> CaregiverResponse | None:
        """Fetch simulated response attached to `offer_id` within `agency_id`."""
        return self._session.scalar(
            select(CaregiverResponse).where(
                CaregiverResponse.agency_id == agency_id,
                CaregiverResponse.offer_id == offer_id,
            )
        )

    def add_offer(self, offer: Offer) -> Offer:
        """Persist a new Offer row and return it with DB defaults."""
        self._session.add(offer)
        self._session.flush()
        return offer

    def add_response(self, response: CaregiverResponse) -> CaregiverResponse:
        """Persist a new CaregiverResponse row."""
        self._session.add(response)
        self._session.flush()
        return response

    def transition_offer_atomic(
        self,
        *,
        agency_id: UUID,
        offer_id: UUID,
        expected_version: int,
        to_status: str,
        sent_at: datetime | None = None,
        expires_at: datetime | None = None,
        response_at: datetime | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> Offer | None:
        """Atomically update Offer status using optimistic concurrency `expected_version`."""
        values: dict[str, Any] = {
            "status": to_status,
            "version": expected_version + 1,
        }
        if sent_at is not None:
            values["sent_at"] = sent_at
        if expires_at is not None:
            values["expires_at"] = expires_at
        if response_at is not None:
            values["response_at"] = response_at
        if metadata_json is not None:
            values["metadata_json"] = metadata_json

        stmt = (
            update(Offer)
            .where(
                Offer.id == offer_id,
                Offer.agency_id == agency_id,
                Offer.version == expected_version,
            )
            .values(**values)
            .returning(Offer)
        )
        updated = self._session.scalars(stmt).first()
        if updated is not None:
            self._session.expire(updated)
        return updated
