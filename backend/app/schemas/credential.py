"""Credential Pydantic v2 schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import AwareDatetime, ORMBaseModel

CredentialStatus = Literal["valid", "expired", "revoked", "invalid", "pending_verification"]


class CredentialCreate(BaseModel):
    """Payload to create an agency-scoped caregiver credential."""

    agency_id: UUID
    caregiver_id: UUID
    credential_type: str = Field(min_length=2, max_length=80)
    credential_number_synthetic: str = Field(min_length=2, max_length=80)
    status: CredentialStatus = "valid"
    issued_at: AwareDatetime
    expires_at: AwareDatetime
    invalidated_at: AwareDatetime | None = None
    invalidation_reason: str | None = Field(default=None, max_length=255)
    verification_source: str = Field(default="synthetic_registry", max_length=80)

    @model_validator(mode="after")
    def validate_dates(self) -> "CredentialCreate":
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at must be strictly after issued_at")
        return self


class CredentialInvalidate(BaseModel):
    """Payload to invalidate or revoke a credential."""

    status: Literal["revoked", "invalid", "expired"] = "invalid"
    invalidation_reason: str = Field(min_length=2, max_length=255)
    invalidated_at: AwareDatetime


class CredentialRead(ORMBaseModel):
    """Serialized credential view."""

    id: UUID
    agency_id: UUID
    caregiver_id: UUID
    credential_type: str
    credential_number_synthetic: str
    status: str
    issued_at: datetime
    expires_at: datetime
    invalidated_at: datetime | None
    invalidation_reason: str | None
    verification_source: str
    version: int
    created_at: datetime
    updated_at: datetime
