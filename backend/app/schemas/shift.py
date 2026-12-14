"""Shift, ShiftRequirement, ShiftAssignment, and ShiftEvent Pydantic v2 schemas."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import AwareDatetime, ORMBaseModel

ShiftStatus = Literal[
    "scheduled", "uncovered", "in_recovery", "assigned", "completed", "cancelled", "archived"
]
ShiftUrgency = Literal["low", "medium", "high", "critical"]
AssignmentStatus = Literal["proposed", "confirmed", "cancelled", "completed", "superseded"]
ShiftEventType = Literal[
    "shift_created",
    "caregiver_cancellation",
    "shift_uncovered",
    "assignment_proposed",
    "assignment_confirmed",
    "shift_cancelled",
]


class ShiftCreate(BaseModel):
    """Payload to create an agency-scoped shift."""

    agency_id: UUID
    client_id: UUID
    external_ref: str = Field(min_length=2, max_length=80)
    start_at: AwareDatetime
    end_at: AwareDatetime
    timezone: str = Field(default="America/New_York", min_length=2, max_length=64)
    service_region: str = Field(min_length=2, max_length=80)
    status: ShiftStatus = "scheduled"
    urgency: ShiftUrgency = "medium"
    required_staff_count: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_interval(self) -> "ShiftCreate":
        if self.end_at <= self.start_at:
            raise ValueError("end_at must be strictly after start_at")
        return self


class ShiftRead(ORMBaseModel):
    """Serialized shift view."""

    id: UUID
    agency_id: UUID
    client_id: UUID
    external_ref: str
    start_at: datetime
    end_at: datetime
    timezone: str
    service_region: str
    status: str
    urgency: str
    required_staff_count: int
    version: int
    created_at: datetime
    updated_at: datetime


class ShiftRequirementCreate(BaseModel):
    """Payload to attach a skill requirement to a shift."""

    agency_id: UUID
    shift_id: UUID
    skill_id: UUID
    minimum_proficiency: int = Field(default=2, ge=1, le=5)
    is_mandatory: bool = True


class ShiftRequirementRead(ORMBaseModel):
    """Serialized shift requirement."""

    id: UUID
    agency_id: UUID
    shift_id: UUID
    skill_id: UUID
    minimum_proficiency: int
    is_mandatory: bool
    created_at: datetime
    updated_at: datetime


class ShiftAssignmentCreate(BaseModel):
    """Payload to create a shift assignment."""

    agency_id: UUID
    shift_id: UUID
    caregiver_id: UUID
    status: AssignmentStatus = "proposed"
    assignment_start_at: AwareDatetime
    assignment_end_at: AwareDatetime
    proposal_version: int | None = None
    approved_by_actor: str | None = Field(default=None, max_length=120)
    approved_at: AwareDatetime | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def validate_interval(self) -> "ShiftAssignmentCreate":
        if self.assignment_end_at <= self.assignment_start_at:
            raise ValueError("assignment_end_at must be strictly after assignment_start_at")
        return self


class ShiftAssignmentRead(ORMBaseModel):
    """Serialized shift assignment."""

    id: UUID
    agency_id: UUID
    shift_id: UUID
    caregiver_id: UUID
    status: str
    assignment_start_at: datetime
    assignment_end_at: datetime
    proposal_version: int | None
    approved_by_actor: str | None
    approved_at: datetime | None
    assigned_at: datetime
    notes: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class ShiftEventCreate(BaseModel):
    """Payload to record an idempotent shift domain event."""

    agency_id: UUID
    shift_id: UUID
    caregiver_id: UUID | None = None
    event_type: ShiftEventType
    source: str = Field(min_length=2, max_length=64)
    idempotency_key: str = Field(min_length=2, max_length=160)
    actor_id: str | None = Field(default=None, max_length=120)
    correlation_id: str | None = Field(default=None, max_length=120)
    event_payload: dict[str, Any] = Field(default_factory=dict)
    occurred_at: AwareDatetime


class ShiftEventRead(ORMBaseModel):
    """Serialized shift event."""

    id: UUID
    agency_id: UUID
    shift_id: UUID
    caregiver_id: UUID | None
    event_type: str
    source: str
    idempotency_key: str
    actor_id: str | None
    correlation_id: str | None
    event_payload: dict[str, Any]
    occurred_at: datetime
    received_at: datetime
