"""Skill and CaregiverSkill ORM entities."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.agency import Agency
    from app.models.caregiver import Caregiver
    from app.models.shift import ShiftRequirement


class Skill(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized skill definition scoped to an agency."""

    __tablename__ = "skills"
    __table_args__ = (
        UniqueConstraint("agency_id", "code", name="uq_skills_agency_code"),
        UniqueConstraint("id", "agency_id", name="uq_skills_id_agency"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")

    agency: Mapped["Agency"] = relationship(back_populates="skills")
    caregiver_links: Mapped[list["CaregiverSkill"]] = relationship(
        back_populates="skill",
        overlaps="caregiver,skills",
    )
    shift_requirements: Mapped[list["ShiftRequirement"]] = relationship(
        back_populates="skill",
        overlaps="shift,requirements",
    )


class CaregiverSkill(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Association between a caregiver and an agency skill with proficiency."""

    __tablename__ = "caregiver_skills"
    __table_args__ = (
        ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            ondelete="CASCADE",
            name="fk_caregiver_skills_caregiver_agency",
        ),
        ForeignKeyConstraint(
            ["skill_id", "agency_id"],
            ["skills.id", "skills.agency_id"],
            ondelete="CASCADE",
            name="fk_caregiver_skills_skill_agency",
        ),
        UniqueConstraint("caregiver_id", "skill_id", name="uq_caregiver_skills_pair"),
        CheckConstraint(
            "proficiency >= 1 AND proficiency <= 5", name="caregiver_skill_proficiency"
        ),
        Index("ix_caregiver_skills_agency_skill", "agency_id", "skill_id"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    caregiver_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    skill_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    proficiency: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default="3")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    caregiver: Mapped["Caregiver"] = relationship(
        back_populates="skills",
        foreign_keys=[caregiver_id],
        overlaps="caregiver_links,skill,skills",
    )
    skill: Mapped["Skill"] = relationship(
        back_populates="caregiver_links",
        foreign_keys=[skill_id],
        overlaps="caregiver,caregiver_links,skills",
    )
