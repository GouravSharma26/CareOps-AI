"""API request/response schemas for skill endpoints."""

from pydantic import BaseModel, Field

from app.schemas.skill import SkillRead


class SkillCreateRequest(BaseModel):
    """API payload to create an agency-scoped skill."""

    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=120)
    description: str = ""


__all__ = ["SkillCreateRequest", "SkillRead"]
