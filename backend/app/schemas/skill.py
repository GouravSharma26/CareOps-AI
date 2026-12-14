"""Skill and CaregiverSkill Pydantic v2 schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import AwareDatetime, ORMBaseModel


class SkillCreate(BaseModel):
    """Payload to create an agency-scoped skill."""

    agency_id: UUID
    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=120)
    description: str = ""


class SkillRead(ORMBaseModel):
    """Serialized skill view."""

    id: UUID
    agency_id: UUID
    code: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime


class CaregiverSkillCreate(BaseModel):
    """Payload to assign a skill to a caregiver."""

    agency_id: UUID
    caregiver_id: UUID
    skill_id: UUID
    proficiency: int = Field(default=3, ge=1, le=5)
    verified_at: AwareDatetime | None = None


class CaregiverSkillRead(ORMBaseModel):
    """Serialized caregiver-skill link."""

    id: UUID
    agency_id: UUID
    caregiver_id: UUID
    skill_id: UUID
    proficiency: int
    verified_at: datetime | None
    created_at: datetime
    updated_at: datetime
