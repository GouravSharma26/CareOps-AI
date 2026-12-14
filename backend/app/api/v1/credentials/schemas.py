"""API request/response schemas for caregiver credential endpoints."""

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import AwareDatetime
from app.schemas.credential import CredentialRead, CredentialStatus


class CredentialCreateRequest(BaseModel):
    """API payload to create a credential for a caregiver."""

    credential_type: str = Field(min_length=2, max_length=80)
    credential_number_synthetic: str = Field(min_length=2, max_length=80)
    status: CredentialStatus = "valid"
    issued_at: AwareDatetime
    expires_at: AwareDatetime
    invalidated_at: AwareDatetime | None = None
    invalidation_reason: str | None = Field(default=None, max_length=255)
    verification_source: str = Field(default="synthetic_registry", max_length=80)

    @model_validator(mode="after")
    def validate_dates(self) -> "CredentialCreateRequest":
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at must be strictly after issued_at")
        return self


__all__ = ["CredentialCreateRequest", "CredentialRead", "CredentialStatus"]
