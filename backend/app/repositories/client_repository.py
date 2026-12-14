"""Agency-scoped client persistence repository."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.client import Client
from app.schemas.client import ClientCreate


class ClientRepository:
    """Data access for agency-scoped Client records."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, payload: ClientCreate, *, entity_id: UUID | None = None) -> Client:
        """Insert a new client scoped to `payload.agency_id`."""
        client = Client(
            id=entity_id,
            agency_id=payload.agency_id,
            synthetic_code=payload.synthetic_code,
            display_name=payload.display_name,
            service_region=payload.service_region,
            service_address_synthetic=payload.service_address_synthetic,
            care_notes_category=payload.care_notes_category,
            status=payload.status,
        )
        self._session.add(client)
        self._session.flush()
        return client

    def get_by_id(self, *, agency_id: UUID, client_id: UUID) -> Client | None:
        """Fetch a client strictly scoped by `agency_id`."""
        stmt = select(Client).where(Client.id == client_id, Client.agency_id == agency_id)
        return self._session.scalar(stmt)

    def get_by_code(self, *, agency_id: UUID, synthetic_code: str) -> Client | None:
        """Fetch a client by agency-unique synthetic code."""
        stmt = select(Client).where(
            Client.agency_id == agency_id,
            Client.synthetic_code == synthetic_code,
        )
        return self._session.scalar(stmt)

    def list_for_agency(
        self, agency_id: UUID, *, limit: int = 200, offset: int = 0
    ) -> list[Client]:
        """List clients belonging to `agency_id`."""
        stmt = (
            select(Client)
            .where(Client.agency_id == agency_id)
            .order_by(Client.synthetic_code)
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt))
