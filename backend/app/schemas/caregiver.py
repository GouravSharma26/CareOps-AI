"""Caregiver Pydantic v2 schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMBaseModel

CaregiverStatus = Literal["active", "inactive", "on_leave"]


class CaregiverCreate(BaseModel):
    """Payload to create an agency-scoped synthetic caregiver."""

    agency_id: UUID
    synthetic_code: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=2, max_length=160)
    synthetic_phone: str = Field(min_length=7, max_length=40)
    status: CaregiverStatus = "active"
    home_region: str = Field(min_length=2, max_length=80)
    max_weekly_minutes: int = Field(default=2400, ge=0, le=10080)


class CaregiverRead(ORMBaseModel):
    """Serialized caregiver view."""

    id: UUID
    agency_id: UUID
    synthetic_code: str
    display_name: str
    synthetic_phone: str
    status: str
    home_region: str
    max_weekly_minutes: int
    version: int
    created_at: datetime
    updated_at: datetime
