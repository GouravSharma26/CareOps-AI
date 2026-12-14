"""Agency persistence repository."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agency import Agency
from app.schemas.agency import AgencyCreate


class AgencyRepository:
    """Data access for synthetic Agency records."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, payload: AgencyCreate, *, entity_id: UUID | None = None) -> Agency:
        """Insert a new agency and flush within the active transaction."""
        agency = Agency(
            id=entity_id,
            slug=payload.slug,
            name=payload.name,
            timezone=payload.timezone,
            status=payload.status,
            settings_json=payload.settings_json,
        )
        self._session.add(agency)
        self._session.flush()
        return agency

    def get_by_id(self, agency_id: UUID) -> Agency | None:
        """Fetch an agency by primary key."""
        return self._session.get(Agency, agency_id)

    def get_by_slug(self, slug: str) -> Agency | None:
        """Fetch an agency by unique slug."""
        stmt = select(Agency).where(Agency.slug == slug)
        return self._session.scalar(stmt)

    def list_all(self, *, limit: int = 100, offset: int = 0) -> list[Agency]:
        """List agencies ordered by slug."""
        stmt = select(Agency).order_by(Agency.slug).limit(limit).offset(offset)
        return list(self._session.scalars(stmt))

    def update(
        self,
        agency: Agency,
        *,
        name: str | None = None,
        timezone: str | None = None,
        status: str | None = None,
        settings_json: dict[str, object] | None = None,
    ) -> Agency:
        """Apply partial updates to an existing agency and flush."""
        if name is not None:
            agency.name = name
        if timezone is not None:
            agency.timezone = timezone
        if status is not None:
            agency.status = status
        if settings_json is not None:
            agency.settings_json = dict(settings_json)
        self._session.flush()
        return agency
