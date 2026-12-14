"""CaregiverAvailability Pydantic v2 schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import AwareDatetime, ORMBaseModel

AvailabilityStatus = Literal["available", "unavailable", "preferred", "tentative"]


class AvailabilityCreate(BaseModel):
    """Payload to create a timezone-aware availability window."""

    agency_id: UUID
    caregiver_id: UUID
    start_at: AwareDatetime
    end_at: AwareDatetime
    availability_status: AvailabilityStatus = "available"
    source: str = Field(default="synthetic_seed", min_length=2, max_length=64)

    @model_validator(mode="after")
    def validate_interval(self) -> "AvailabilityCreate":
        if self.end_at <= self.start_at:
            raise ValueError("end_at must be strictly after start_at")
        return self


class AvailabilityRead(ORMBaseModel):
    """Serialized availability window view."""

    id: UUID
    agency_id: UUID
    caregiver_id: UUID
    start_at: datetime
    end_at: datetime
    availability_status: str
    source: str
    version: int
    created_at: datetime
    updated_at: datetime
