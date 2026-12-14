"""Pydantic v2 schemas for CareOps AI domain entities and reports."""

from app.schemas.agency import AgencyCreate, AgencyRead, AgencyUpdate
from app.schemas.availability import AvailabilityCreate, AvailabilityRead
from app.schemas.caregiver import CaregiverCreate, CaregiverRead
from app.schemas.client import ClientCreate, ClientRead
from app.schemas.common import AwareDatetime, SeedReport, ValidationIssue, ValidationReport
from app.schemas.credential import CredentialCreate, CredentialInvalidate, CredentialRead
from app.schemas.shift import (
    ShiftAssignmentCreate,
    ShiftAssignmentRead,
    ShiftCreate,
    ShiftEventCreate,
    ShiftEventRead,
    ShiftRead,
    ShiftRequirementCreate,
    ShiftRequirementRead,
)
from app.schemas.skill import CaregiverSkillCreate, CaregiverSkillRead, SkillCreate, SkillRead

__all__ = [
    "AgencyCreate",
    "AgencyRead",
    "AgencyUpdate",
    "AvailabilityCreate",
    "AvailabilityRead",
    "AwareDatetime",
    "CaregiverCreate",
    "CaregiverRead",
    "CaregiverSkillCreate",
    "CaregiverSkillRead",
    "ClientCreate",
    "ClientRead",
    "CredentialCreate",
    "CredentialInvalidate",
    "CredentialRead",
    "SeedReport",
    "ShiftAssignmentCreate",
    "ShiftAssignmentRead",
    "ShiftCreate",
    "ShiftEventCreate",
    "ShiftEventRead",
    "ShiftRead",
    "ShiftRequirementCreate",
    "ShiftRequirementRead",
    "SkillCreate",
    "SkillRead",
    "ValidationIssue",
    "ValidationReport",
]
