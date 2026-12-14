"""Client ORM entity."""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.agency import Agency
    from app.models.shift import Shift


class Client(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Fictional home-care client scoped to an agency."""

    __tablename__ = "clients"
    __table_args__ = (
        UniqueConstraint("agency_id", "synthetic_code", name="uq_clients_agency_code"),
        UniqueConstraint("id", "agency_id", name="uq_clients_id_agency"),
        CheckConstraint("status IN ('active', 'inactive')", name="client_status"),
        Index("ix_clients_agency_region", "agency_id", "service_region"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    synthetic_code: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    service_region: Mapped[str] = mapped_column(String(80), nullable=False)
    service_address_synthetic: Mapped[str] = mapped_column(String(255), nullable=False)
    care_notes_category: Mapped[str] = mapped_column(
        String(80), nullable=False, default="standard_adl", server_default="standard_adl"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", server_default="active"
    )

    agency: Mapped["Agency"] = relationship(back_populates="clients")
    shifts: Mapped[list["Shift"]] = relationship(back_populates="client", overlaps="agency,shifts")
