"""API request/response schemas for shifts, assignments, cancellation, and archival."""

from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import AwareDatetime
from app.schemas.shift import (
    AssignmentStatus,
    ShiftAssignmentRead,
    ShiftEventRead,
    ShiftRead,
    ShiftRequirementRead,
    ShiftStatus,
    ShiftUrgency,
)


class ShiftCreateRequest(BaseModel):
    """API payload to create an agency-scoped shift."""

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
    def validate_interval(self) -> "ShiftCreateRequest":
        if self.end_at <= self.start_at:
            raise ValueError("end_at must be strictly after start_at")
        return self


class ShiftPatchRequest(BaseModel):
    """Optimistically versioned partial update payload for a shift."""

    version: int = Field(ge=1)
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    timezone: str | None = Field(default=None, min_length=2, max_length=64)
    service_region: str | None = Field(default=None, min_length=2, max_length=80)
    status: ShiftStatus | None = None
    urgency: ShiftUrgency | None = None
    required_staff_count: int | None = Field(default=None, ge=1)


class ShiftDetailRead(ShiftRead):
    """Detailed shift view including skill requirements and assignments."""

    requirements: list[ShiftRequirementRead] = Field(default_factory=list)
    assignments: list[ShiftAssignmentRead] = Field(default_factory=list)


class ShiftAssignmentCreateRequest(BaseModel):
    """API payload to attach a caregiver assignment to an agency-scoped shift."""

    caregiver_id: UUID
    status: AssignmentStatus = "proposed"
    assignment_start_at: AwareDatetime
    assignment_end_at: AwareDatetime
    notes: str | None = None

    @model_validator(mode="after")
    def validate_interval(self) -> "ShiftAssignmentCreateRequest":
        if self.assignment_end_at <= self.assignment_start_at:
            raise ValueError("assignment_end_at must be strictly after assignment_start_at")
        return self


class ShiftCancelRequest(BaseModel):
    """Payload for idempotent shift or caregiver cancellation."""

    caregiver_id: UUID | None = None
    reason: str = Field(default="caregiver_unavailable", min_length=2, max_length=200)
    source: str = Field(default="coordinator_api", min_length=2, max_length=64)
    cancel_entire_shift: bool = False
    version: int | None = Field(default=None, ge=1)
    occurred_at: AwareDatetime | None = None
    trigger_recovery: bool = True


class ShiftCancelResponse(BaseModel):
    """Result returned when a cancellation is recorded or idempotently replayed."""

    event: ShiftEventRead
    shift_id: UUID
    shift_status: str
    shift_version: int
    cancelled_assignment_ids: list[UUID]
    idempotent_replay: bool
    workflow_id: UUID | None = None
    workflow_status: str | None = None
    recommendation_id: UUID | None = None


class ShiftArchiveRequest(BaseModel):
    """Optional optimistic-lock version payload for archiving a shift."""

    version: int | None = Field(default=None, ge=1)


__all__ = [
    "ShiftArchiveRequest",
    "ShiftAssignmentCreateRequest",
    "ShiftAssignmentRead",
    "ShiftCancelRequest",
    "ShiftCancelResponse",
    "ShiftCreateRequest",
    "ShiftDetailRead",
    "ShiftPatchRequest",
    "ShiftRead",
]
