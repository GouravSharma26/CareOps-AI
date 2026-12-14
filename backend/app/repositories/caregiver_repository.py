"""Agency-scoped caregiver, skill, credential, and availability repository."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.availability import CaregiverAvailability
from app.models.caregiver import Caregiver
from app.models.credential import Credential
from app.models.skill import CaregiverSkill, Skill
from app.schemas.availability import AvailabilityCreate
from app.schemas.caregiver import CaregiverCreate
from app.schemas.credential import CredentialCreate, CredentialInvalidate
from app.schemas.skill import CaregiverSkillCreate, SkillCreate


class CaregiverRepository:
    """Data access for agency-scoped caregivers and compliance records."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, payload: CaregiverCreate, *, entity_id: UUID | None = None) -> Caregiver:
        """Create an agency-scoped caregiver."""
        caregiver = Caregiver(
            id=entity_id,
            agency_id=payload.agency_id,
            synthetic_code=payload.synthetic_code,
            display_name=payload.display_name,
            synthetic_phone=payload.synthetic_phone,
            status=payload.status,
            home_region=payload.home_region,
            max_weekly_minutes=payload.max_weekly_minutes,
        )
        self._session.add(caregiver)
        self._session.flush()
        return caregiver

    def get_by_id(self, *, agency_id: UUID, caregiver_id: UUID) -> Caregiver | None:
        """Fetch a caregiver strictly scoped by `agency_id`."""
        stmt = select(Caregiver).where(
            Caregiver.id == caregiver_id,
            Caregiver.agency_id == agency_id,
        )
        return self._session.scalar(stmt)

    def get_by_code(self, *, agency_id: UUID, synthetic_code: str) -> Caregiver | None:
        """Fetch a caregiver by agency-unique synthetic code."""
        stmt = select(Caregiver).where(
            Caregiver.agency_id == agency_id,
            Caregiver.synthetic_code == synthetic_code,
        )
        return self._session.scalar(stmt)

    def list_for_agency(
        self, agency_id: UUID, *, limit: int = 200, offset: int = 0
    ) -> list[Caregiver]:
        """List caregivers belonging to `agency_id`."""
        stmt = (
            select(Caregiver)
            .where(Caregiver.agency_id == agency_id)
            .order_by(Caregiver.synthetic_code)
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt))

    def create_skill(self, payload: SkillCreate, *, entity_id: UUID | None = None) -> Skill:
        """Create an agency-scoped skill definition."""
        skill = Skill(
            id=entity_id,
            agency_id=payload.agency_id,
            code=payload.code,
            name=payload.name,
            description=payload.description,
        )
        self._session.add(skill)
        self._session.flush()
        return skill

    def get_skill_by_code(self, *, agency_id: UUID, code: str) -> Skill | None:
        """Fetch an agency-scoped skill by code."""
        stmt = select(Skill).where(Skill.agency_id == agency_id, Skill.code == code)
        return self._session.scalar(stmt)

    def add_caregiver_skill(
        self, payload: CaregiverSkillCreate, *, entity_id: UUID | None = None
    ) -> CaregiverSkill:
        """Attach a skill to a caregiver within the same agency."""
        link = CaregiverSkill(
            id=entity_id,
            agency_id=payload.agency_id,
            caregiver_id=payload.caregiver_id,
            skill_id=payload.skill_id,
            proficiency=payload.proficiency,
            verified_at=payload.verified_at,
        )
        self._session.add(link)
        self._session.flush()
        return link

    def list_caregiver_skills(self, *, agency_id: UUID, caregiver_id: UUID) -> list[CaregiverSkill]:
        """List skills assigned to a caregiver within `agency_id`."""
        stmt = select(CaregiverSkill).where(
            CaregiverSkill.agency_id == agency_id,
            CaregiverSkill.caregiver_id == caregiver_id,
        )
        return list(self._session.scalars(stmt))

    def create_credential(
        self, payload: CredentialCreate, *, entity_id: UUID | None = None
    ) -> Credential:
        """Create a caregiver credential record."""
        cred = Credential(
            id=entity_id,
            agency_id=payload.agency_id,
            caregiver_id=payload.caregiver_id,
            credential_type=payload.credential_type,
            credential_number_synthetic=payload.credential_number_synthetic,
            status=payload.status,
            issued_at=payload.issued_at,
            expires_at=payload.expires_at,
            invalidated_at=payload.invalidated_at,
            invalidation_reason=payload.invalidation_reason,
            verification_source=payload.verification_source,
        )
        self._session.add(cred)
        self._session.flush()
        return cred

    def invalidate_credential(
        self,
        *,
        agency_id: UUID,
        credential_id: UUID,
        payload: CredentialInvalidate,
    ) -> Credential | None:
        """Mark an agency-scoped credential invalid/revoked/expired."""
        stmt = select(Credential).where(
            Credential.id == credential_id,
            Credential.agency_id == agency_id,
        )
        cred = self._session.scalar(stmt)
        if cred is None:
            return None
        cred.status = payload.status
        cred.invalidated_at = payload.invalidated_at
        cred.invalidation_reason = payload.invalidation_reason
        cred.version += 1
        self._session.flush()
        return cred

    def list_valid_credentials(
        self, *, agency_id: UUID, caregiver_id: UUID, as_of: datetime
    ) -> list[Credential]:
        """List non-invalidated, non-expired credentials for a caregiver as of `as_of`."""
        stmt = select(Credential).where(
            Credential.agency_id == agency_id,
            Credential.caregiver_id == caregiver_id,
            Credential.status == "valid",
            Credential.expires_at > as_of,
            Credential.invalidated_at.is_(None),
        )
        return list(self._session.scalars(stmt))

    def add_availability(
        self, payload: AvailabilityCreate, *, entity_id: UUID | None = None
    ) -> CaregiverAvailability:
        """Create a caregiver availability window."""
        window = CaregiverAvailability(
            id=entity_id,
            agency_id=payload.agency_id,
            caregiver_id=payload.caregiver_id,
            start_at=payload.start_at,
            end_at=payload.end_at,
            availability_status=payload.availability_status,
            source=payload.source,
        )
        self._session.add(window)
        self._session.flush()
        return window

    def list_availability(
        self, *, agency_id: UUID, caregiver_id: UUID
    ) -> list[CaregiverAvailability]:
        """List availability windows for an agency-scoped caregiver."""
        stmt = (
            select(CaregiverAvailability)
            .where(
                CaregiverAvailability.agency_id == agency_id,
                CaregiverAvailability.caregiver_id == caregiver_id,
            )
            .order_by(CaregiverAvailability.start_at)
        )
        return list(self._session.scalars(stmt))
