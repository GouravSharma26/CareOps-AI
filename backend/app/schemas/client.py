"""Client Pydantic v2 schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMBaseModel

ClientStatus = Literal["active", "inactive"]


class ClientCreate(BaseModel):
    """Payload to create an agency-scoped synthetic client."""

    agency_id: UUID
    synthetic_code: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=2, max_length=160)
    service_region: str = Field(min_length=2, max_length=80)
    service_address_synthetic: str = Field(min_length=4, max_length=255)
    care_notes_category: str = Field(default="standard_adl", min_length=2, max_length=80)
    status: ClientStatus = "active"


class ClientRead(ORMBaseModel):
    """Serialized client view."""

    id: UUID
    agency_id: UUID
    synthetic_code: str
    display_name: str
    service_region: str
    service_address_synthetic: str
    care_notes_category: str
    status: str
    created_at: datetime
    updated_at: datetime
