"""API request/response schemas for caregiver availability endpoints."""

from pydantic import BaseModel, Field, model_validator

from app.schemas.availability import AvailabilityRead, AvailabilityStatus
from app.schemas.common import AwareDatetime


class AvailabilityCreateRequest(BaseModel):
    """API payload to create an availability window for a caregiver."""

    start_at: AwareDatetime
    end_at: AwareDatetime
    availability_status: AvailabilityStatus = "available"
    source: str = Field(default="coordinator_api", min_length=2, max_length=64)

    @model_validator(mode="after")
    def validate_interval(self) -> "AvailabilityCreateRequest":
        if self.end_at <= self.start_at:
            raise ValueError("end_at must be strictly after start_at")
        return self


class AvailabilityPatchRequest(BaseModel):
    """Optimistically versioned update payload for an availability window."""

    version: int = Field(ge=1)
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    availability_status: AvailabilityStatus | None = None
    source: str | None = Field(default=None, min_length=2, max_length=64)


__all__ = [
    "AvailabilityCreateRequest",
    "AvailabilityPatchRequest",
    "AvailabilityRead",
    "AvailabilityStatus",
]
