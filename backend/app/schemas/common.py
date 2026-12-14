"""Shared Pydantic v2 schema helpers, timezone validators, and report contracts."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def ensure_tz_aware(value: datetime) -> datetime:
    """Reject naive datetimes so all persisted timestamps remain timezone-aware."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Datetime must include timezone information (UTC recommended)")
    return value


AwareDatetime = Annotated[datetime, AfterValidator(ensure_tz_aware)]


class ORMBaseModel(BaseModel):
    """Base schema configured for SQLAlchemy 2 ORM attribute mapping."""

    model_config = ConfigDict(from_attributes=True)


class ValidationIssue(BaseModel):
    """Single data quality or invariant violation."""

    entity: str
    identifier: str
    rule: str
    message: str


class ValidationReport(BaseModel):
    """Outcome of deterministic synthetic dataset validation."""

    valid: bool
    checked_records: int
    issues: list[ValidationIssue] = Field(default_factory=list)


class SeedReport(BaseModel):
    """Reproducible summary emitted by the synthetic data seed pipeline."""

    seed_run_id: UUID | None = None
    status: str = "completed"
    profile: str
    generator_version: str
    dataset_version: str
    seed: int
    checksum: str
    parameters: dict[str, Any]
    counts: dict[str, int]
    inserted_counts: dict[str, int]
    idempotent_replay: bool
