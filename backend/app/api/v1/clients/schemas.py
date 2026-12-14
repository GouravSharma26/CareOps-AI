"""API request/response schemas for client endpoints."""

from pydantic import BaseModel, Field

from app.schemas.client import ClientRead, ClientStatus


class ClientCreateRequest(BaseModel):
    """API payload to create an agency-scoped client (agency comes from JWT)."""

    synthetic_code: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=2, max_length=160)
    service_region: str = Field(min_length=2, max_length=80)
    service_address_synthetic: str = Field(min_length=4, max_length=255)
    care_notes_category: str = Field(default="standard_adl", min_length=2, max_length=80)
    status: ClientStatus = "active"


class ClientPatchRequest(BaseModel):
    """Partial update payload for a client."""

    display_name: str | None = Field(default=None, min_length=2, max_length=160)
    service_region: str | None = Field(default=None, min_length=2, max_length=80)
    service_address_synthetic: str | None = Field(default=None, min_length=4, max_length=255)
    care_notes_category: str | None = Field(default=None, min_length=2, max_length=80)
    status: ClientStatus | None = None


__all__ = ["ClientCreateRequest", "ClientPatchRequest", "ClientRead"]
