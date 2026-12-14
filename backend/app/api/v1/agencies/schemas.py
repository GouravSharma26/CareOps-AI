"""API schemas for agency profile and summary endpoints."""

from pydantic import BaseModel

from app.schemas.agency import AgencyRead, AgencyUpdate


class AgencyOperationalCounts(BaseModel):
    """Live agency-scoped operational entity counts."""

    clients: int
    caregivers: int
    shifts: int
    events: int


class AgencySummaryRead(BaseModel):
    """Combined agency profile and live operational record counts."""

    agency: AgencyRead
    counts: AgencyOperationalCounts


__all__ = ["AgencyOperationalCounts", "AgencyRead", "AgencySummaryRead", "AgencyUpdate"]
