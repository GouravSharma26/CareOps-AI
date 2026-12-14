"""Agency Pydantic v2 schemas."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMBaseModel

AgencyStatus = Literal["active", "inactive", "suspended"]


class AgencyCreate(BaseModel):
    """Payload to create a synthetic agency tenant."""

    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=2, max_length=200)
    timezone: str = Field(default="America/New_York", min_length=2, max_length=64)
    status: AgencyStatus = "active"
    settings_json: dict[str, Any] = Field(default_factory=dict)


class AgencyUpdate(BaseModel):
    """Partial update payload for an agency."""

    name: str | None = Field(default=None, min_length=2, max_length=200)
    timezone: str | None = Field(default=None, min_length=2, max_length=64)
    status: AgencyStatus | None = None
    settings_json: dict[str, Any] | None = None


class AgencyRead(ORMBaseModel):
    """Serialized agency view."""

    id: UUID
    slug: str
    name: str
    timezone: str
    status: str
    settings_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
