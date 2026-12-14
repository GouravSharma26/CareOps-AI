"""Agency ORM entity."""

from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, CheckConstraint, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.caregiver import Caregiver
    from app.models.client import Client
    from app.models.shift import Shift
    from app.models.skill import Skill


class Agency(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Synthetic home-care agency tenant root."""

    __tablename__ = "agencies"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_agencies_slug"),
        CheckConstraint("status IN ('active', 'inactive', 'suspended')", name="agency_status"),
    )

    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="America/New_York", server_default="America/New_York"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", server_default="active"
    )
    settings_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default="{}",
    )

    clients: Mapped[list["Client"]] = relationship(back_populates="agency")
    caregivers: Mapped[list["Caregiver"]] = relationship(back_populates="agency")
    skills: Mapped[list["Skill"]] = relationship(back_populates="agency")
    shifts: Mapped[list["Shift"]] = relationship(back_populates="agency", overlaps="client,shifts")
