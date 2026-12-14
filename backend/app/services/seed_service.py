"""Transactional, idempotent synthetic data seeding service."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.availability import CaregiverAvailability
from app.models.credential import Credential
from app.models.shift import ShiftAssignment, ShiftRequirement
from app.models.skill import CaregiverSkill
from app.repositories.agency_repository import AgencyRepository
from app.repositories.caregiver_repository import CaregiverRepository
from app.repositories.client_repository import ClientRepository
from app.repositories.event_repository import EventRepository
from app.repositories.shift_repository import ShiftRepository
from app.schemas.common import SeedReport
from app.services.data_validation import validate_synthetic_dataset
from app.simulation.generators.synthetic_data import SyntheticDataset


class SeedService:
    """Idempotently validates and loads a SyntheticDataset into PostgreSQL."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._agencies = AgencyRepository(session)
        self._clients = ClientRepository(session)
        self._caregivers = CaregiverRepository(session)
        self._shifts = ShiftRepository(session)
        self._events = EventRepository(session)

    def seed_dataset(self, dataset: SyntheticDataset) -> SeedReport:
        """Validate and idempotently insert all entities within a single transaction."""
        validation = validate_synthetic_dataset(dataset)
        if not validation.valid:
            first_issue = validation.issues[0]
            raise ValueError(
                f"Synthetic dataset validation failed ({first_issue.entity}.{first_issue.rule}): "
                f"{first_issue.message}"
            )

        inserted: dict[str, int] = {key: 0 for key in dataset.counts()}

        for ag_rec in dataset.agencies:
            if self._agencies.get_by_slug(ag_rec.payload.slug) is None:
                self._agencies.create(ag_rec.payload, entity_id=ag_rec.entity_id)
                inserted["agencies"] += 1

        for sk_rec in dataset.skills:
            if (
                self._caregivers.get_skill_by_code(
                    agency_id=sk_rec.payload.agency_id, code=sk_rec.payload.code
                )
                is None
            ):
                self._caregivers.create_skill(sk_rec.payload, entity_id=sk_rec.entity_id)
                inserted["skills"] += 1

        for cl_rec in dataset.clients:
            if (
                self._clients.get_by_code(
                    agency_id=cl_rec.payload.agency_id,
                    synthetic_code=cl_rec.payload.synthetic_code,
                )
                is None
            ):
                self._clients.create(cl_rec.payload, entity_id=cl_rec.entity_id)
                inserted["clients"] += 1

        for cg_rec in dataset.caregivers:
            if (
                self._caregivers.get_by_code(
                    agency_id=cg_rec.payload.agency_id,
                    synthetic_code=cg_rec.payload.synthetic_code,
                )
                is None
            ):
                self._caregivers.create(cg_rec.payload, entity_id=cg_rec.entity_id)
                inserted["caregivers"] += 1

        for cs_rec in dataset.caregiver_skills:
            existing_cs = self._session.scalar(
                select(CaregiverSkill).where(
                    CaregiverSkill.caregiver_id == cs_rec.payload.caregiver_id,
                    CaregiverSkill.skill_id == cs_rec.payload.skill_id,
                )
            )
            if existing_cs is None:
                self._caregivers.add_caregiver_skill(cs_rec.payload, entity_id=cs_rec.entity_id)
                inserted["caregiver_skills"] += 1

        for cred_rec in dataset.credentials:
            existing_cred = self._session.scalar(
                select(Credential).where(
                    Credential.agency_id == cred_rec.payload.agency_id,
                    Credential.caregiver_id == cred_rec.payload.caregiver_id,
                    Credential.credential_type == cred_rec.payload.credential_type,
                    Credential.credential_number_synthetic
                    == cred_rec.payload.credential_number_synthetic,
                )
            )
            if existing_cred is None:
                self._caregivers.create_credential(cred_rec.payload, entity_id=cred_rec.entity_id)
                inserted["credentials"] += 1

        for av_rec in dataset.availability_windows:
            existing_av = self._session.scalar(
                select(CaregiverAvailability).where(
                    CaregiverAvailability.agency_id == av_rec.payload.agency_id,
                    CaregiverAvailability.caregiver_id == av_rec.payload.caregiver_id,
                    CaregiverAvailability.start_at == av_rec.payload.start_at,
                    CaregiverAvailability.end_at == av_rec.payload.end_at,
                )
            )
            if existing_av is None:
                self._caregivers.add_availability(av_rec.payload, entity_id=av_rec.entity_id)
                inserted["caregiver_availability"] += 1

        for sh_rec in dataset.shifts:
            if (
                self._shifts.get_by_external_ref(
                    agency_id=sh_rec.payload.agency_id,
                    external_ref=sh_rec.payload.external_ref,
                )
                is None
            ):
                self._shifts.create(sh_rec.payload, entity_id=sh_rec.entity_id)
                inserted["shifts"] += 1

        for sr_rec in dataset.shift_requirements:
            existing_sr = self._session.scalar(
                select(ShiftRequirement).where(
                    ShiftRequirement.shift_id == sr_rec.payload.shift_id,
                    ShiftRequirement.skill_id == sr_rec.payload.skill_id,
                )
            )
            if existing_sr is None:
                self._shifts.add_requirement(sr_rec.payload, entity_id=sr_rec.entity_id)
                inserted["shift_requirements"] += 1

        for asg_rec in dataset.shift_assignments:
            if self._session.get(ShiftAssignment, asg_rec.entity_id) is None:
                self._shifts.create_assignment(asg_rec.payload, entity_id=asg_rec.entity_id)
                inserted["shift_assignments"] += 1

        for ev_rec in dataset.shift_events:
            if (
                self._events.get_by_idempotency_key(
                    agency_id=ev_rec.payload.agency_id,
                    source=ev_rec.payload.source,
                    idempotency_key=ev_rec.payload.idempotency_key,
                )
                is None
            ):
                self._events.record_event(ev_rec.payload, entity_id=ev_rec.entity_id)
                inserted["shift_events"] += 1

        total_inserted = sum(inserted.values())
        return SeedReport(
            profile=dataset.profile,
            generator_version=dataset.generator_version,
            dataset_version=dataset.dataset_version,
            seed=dataset.seed,
            checksum=dataset.checksum,
            parameters=dataset.parameters,
            counts=dataset.counts(),
            inserted_counts=inserted,
            idempotent_replay=(total_inserted == 0),
        )
