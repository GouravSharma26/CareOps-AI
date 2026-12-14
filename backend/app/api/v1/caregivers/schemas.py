"""API request/response schemas for caregiver endpoints."""

from pydantic import BaseModel, Field

from app.schemas.caregiver import CaregiverRead, CaregiverStatus


class CaregiverCreateRequest(BaseModel):
    """API payload to create an agency-scoped caregiver."""

    synthetic_code: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=2, max_length=160)
    synthetic_phone: str = Field(min_length=7, max_length=40)
    status: CaregiverStatus = "active"
    home_region: str = Field(min_length=2, max_length=80)
    max_weekly_minutes: int = Field(default=2400, ge=0, le=10080)


class CaregiverPatchRequest(BaseModel):
    """Optimistically versioned partial update payload for a caregiver."""

    version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=2, max_length=160)
    synthetic_phone: str | None = Field(default=None, min_length=7, max_length=40)
    status: CaregiverStatus | None = None
    home_region: str | None = Field(default=None, min_length=2, max_length=80)
    max_weekly_minutes: int | None = Field(default=None, ge=0, le=10080)


__all__ = ["CaregiverCreateRequest", "CaregiverPatchRequest", "CaregiverRead"]
