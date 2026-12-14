"""Agency-scoped client persistence repository."""

from typing import Literal
from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select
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

    def list_and_count_for_agency(
        self,
        agency_id: UUID,
        *,
        status: str | None = None,
        service_region: str | None = None,
        search: str | None = None,
        sort_by: Literal["synthetic_code", "display_name", "created_at", "service_region"] = (
            "synthetic_code"
        ),
        sort_order: Literal["asc", "desc"] = "asc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Client], int]:
        """Return filtered, sorted, paginated clients and total match count."""
        filters: list[ColumnElement[bool]] = [Client.agency_id == agency_id]
        if status is not None:
            filters.append(Client.status == status)
        if service_region is not None:
            filters.append(Client.service_region == service_region)
        if search:
            pattern = f"%{search.strip()}%"
            filters.append(
                or_(
                    Client.display_name.ilike(pattern),
                    Client.synthetic_code.ilike(pattern),
                    Client.service_region.ilike(pattern),
                )
            )

        count_stmt = select(func.count()).select_from(Client).where(*filters)
        total = int(self._session.scalar(count_stmt) or 0)

        sort_column = {
            "synthetic_code": Client.synthetic_code,
            "display_name": Client.display_name,
            "created_at": Client.created_at,
            "service_region": Client.service_region,
        }[sort_by]
        order_expr = sort_column.desc() if sort_order == "desc" else sort_column.asc()

        stmt = (
            select(Client)
            .where(*filters)
            .order_by(order_expr, Client.id.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt)), total

    def update(
        self,
        client: Client,
        *,
        display_name: str | None = None,
        service_region: str | None = None,
        service_address_synthetic: str | None = None,
        care_notes_category: str | None = None,
        status: str | None = None,
    ) -> Client:
        """Apply partial updates to an existing agency-scoped client."""
        if display_name is not None:
            client.display_name = display_name
        if service_region is not None:
            client.service_region = service_region
        if service_address_synthetic is not None:
            client.service_address_synthetic = service_address_synthetic
        if care_notes_category is not None:
            client.care_notes_category = care_notes_category
        if status is not None:
            client.status = status
        self._session.flush()
        return client
