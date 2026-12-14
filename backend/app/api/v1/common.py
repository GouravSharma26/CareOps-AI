"""Shared API v1 response envelopes and pagination schemas."""

from pydantic import BaseModel, Field


class PaginationMeta(BaseModel):
    """Pagination metadata returned with collection responses."""

    total: int
    limit: int
    offset: int


class PaginatedResponse[T](BaseModel):
    """Consistent paginated list response envelope."""

    items: list[T]
    pagination: PaginationMeta


class ErrorBody(BaseModel):
    """Structured error object returned across all non-2xx API responses."""

    code: str
    message: str
    request_id: str | None = None
    details: list[dict[str, object]] | dict[str, object] | None = None


class ErrorEnvelope(BaseModel):
    """Standard API v1 error wrapper."""

    error: ErrorBody = Field(...)
