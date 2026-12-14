"""Transactional, concurrent-safe, idempotent synthetic data seeding service."""

import hashlib
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.agency import Agency
from app.models.availability import CaregiverAvailability
from app.models.base import utc_now
from app.models.caregiver import Caregiver
from app.models.client import Client
from app.models.credential import Credential
from app.models.seed_run import SeedRun
from app.models.shift import Shift, ShiftAssignment, ShiftRequirement
from app.models.shift_event import ShiftEvent
from app.models.skill import CaregiverSkill, Skill
from app.schemas.common import SeedReport
from app.services.data_validation import validate_synthetic_dataset
from app.simulation.generators.synthetic_data import SyntheticDataset


class SeedConflictError(ValueError):
    """Raised when a seed target already exists with a conflicting configuration/checksum."""


def _advisory_lock_key(dataset_version: str, profile: str, seed: int) -> int:
    digest = hashlib.sha256(f"careops-seed:{dataset_version}:{profile}:{seed}".encode()).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


class SeedService:
    """Validates, tracks provenance, and idempotently loads a SyntheticDataset."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def seed_dataset(self, dataset: SyntheticDataset) -> SeedReport:
        """Validate and load `dataset` safely under concurrent PostgreSQL transactions."""
        validation = validate_synthetic_dataset(dataset)
        if not validation.valid:
            first_issue = validation.issues[0]
            raise ValueError(
                f"Synthetic dataset validation failed ({first_issue.entity}.{first_issue.rule}): "
                f"{first_issue.message}"
            )

        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            lock_key = _advisory_lock_key(
                dataset.dataset_version,
                dataset.profile,
                dataset.seed,
            )
            self._session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})

        existing_run = self._session.scalar(
            select(SeedRun)
            .where(
                SeedRun.dataset_version == dataset.dataset_version,
                SeedRun.profile == dataset.profile,
                SeedRun.seed == dataset.seed,
            )
            .with_for_update()
        )

        if existing_run is not None:
            self._ensure_compatible_configuration(existing_run, dataset)
            if existing_run.status == "completed":
                return SeedReport(
                    seed_run_id=existing_run.id,
                    status=existing_run.status,
                    profile=dataset.profile,
                    generator_version=dataset.generator_version,
                    dataset_version=dataset.dataset_version,
                    seed=dataset.seed,
                    checksum=dataset.checksum,
                    parameters=dataset.parameters,
                    counts=dataset.counts(),
                    inserted_counts={key: 0 for key in dataset.counts()},
                    idempotent_replay=True,
                )
            seed_run = existing_run
            seed_run.status = "in_progress"
            seed_run.record_counts_json = dataset.counts()
        else:
            seed_run = SeedRun(
                dataset_version=dataset.dataset_version,
                generator_version=dataset.generator_version,
                profile=dataset.profile,
                seed=dataset.seed,
                dataset_checksum=dataset.checksum,
                parameters_json=dataset.parameters,
                record_counts_json=dataset.counts(),
                status="in_progress",
            )
            self._session.add(seed_run)
        self._session.flush()

        inserted = self._insert_entities_conflict_safe(dataset)
        seed_run.status = "completed"
        seed_run.completed_at = utc_now()
        self._session.flush()

        return SeedReport(
            seed_run_id=seed_run.id,
            status=seed_run.status,
            profile=dataset.profile,
            generator_version=dataset.generator_version,
            dataset_version=dataset.dataset_version,
            seed=dataset.seed,
            checksum=dataset.checksum,
            parameters=dataset.parameters,
            counts=dataset.counts(),
            inserted_counts=inserted,
            idempotent_replay=(sum(inserted.values()) == 0),
        )

    @staticmethod
    def _ensure_compatible_configuration(existing: SeedRun, dataset: SyntheticDataset) -> None:
        mismatches: list[str] = []
        if existing.dataset_checksum != dataset.checksum:
            mismatches.append(
                f"checksum (stored={existing.dataset_checksum}, incoming={dataset.checksum})"
            )
        if existing.generator_version != dataset.generator_version:
            mismatches.append(
                f"generator_version (stored={existing.generator_version}, "
                f"incoming={dataset.generator_version})"
            )
        if existing.parameters_json != dataset.parameters:
            mismatches.append("parameters")
        if mismatches:
            joined = "; ".join(mismatches)
            raise SeedConflictError(
                f"Conflicting dataset configuration for ({dataset.dataset_version}, "
                f"profile={dataset.profile}, seed={dataset.seed}): {joined}"
            )

    def _insert_one_ignore_conflict(self, model: type[Any], values: dict[str, Any]) -> bool:
        stmt = pg_insert(model).values(**values).on_conflict_do_nothing().returning(model.id)
        inserted_id = self._session.scalar(stmt)
        return inserted_id is not None

    def _insert_entities_conflict_safe(self, dataset: SyntheticDataset) -> dict[str, int]:
        inserted: dict[str, int] = {key: 0 for key in dataset.counts()}

        for ag_rec in dataset.agencies:
            if self._insert_one_ignore_conflict(
                Agency,
                {
                    "id": ag_rec.entity_id,
                    "slug": ag_rec.payload.slug,
                    "name": ag_rec.payload.name,
                    "timezone": ag_rec.payload.timezone,
                    "status": ag_rec.payload.status,
                    "settings_json": ag_rec.payload.settings_json,
                },
            ):
                inserted["agencies"] += 1

        for sk_rec in dataset.skills:
            if self._insert_one_ignore_conflict(
                Skill,
                {
                    "id": sk_rec.entity_id,
                    "agency_id": sk_rec.payload.agency_id,
                    "code": sk_rec.payload.code,
                    "name": sk_rec.payload.name,
                    "description": sk_rec.payload.description,
                },
            ):
                inserted["skills"] += 1

        for cl_rec in dataset.clients:
            if self._insert_one_ignore_conflict(
                Client,
                {
                    "id": cl_rec.entity_id,
                    "agency_id": cl_rec.payload.agency_id,
                    "synthetic_code": cl_rec.payload.synthetic_code,
                    "display_name": cl_rec.payload.display_name,
                    "service_region": cl_rec.payload.service_region,
                    "service_address_synthetic": cl_rec.payload.service_address_synthetic,
                    "care_notes_category": cl_rec.payload.care_notes_category,
                    "status": cl_rec.payload.status,
                },
            ):
                inserted["clients"] += 1

        for cg_rec in dataset.caregivers:
            if self._insert_one_ignore_conflict(
                Caregiver,
                {
                    "id": cg_rec.entity_id,
                    "agency_id": cg_rec.payload.agency_id,
                    "synthetic_code": cg_rec.payload.synthetic_code,
                    "display_name": cg_rec.payload.display_name,
                    "synthetic_phone": cg_rec.payload.synthetic_phone,
                    "status": cg_rec.payload.status,
                    "home_region": cg_rec.payload.home_region,
                    "max_weekly_minutes": cg_rec.payload.max_weekly_minutes,
                },
            ):
                inserted["caregivers"] += 1

        for cs_rec in dataset.caregiver_skills:
            if self._insert_one_ignore_conflict(
                CaregiverSkill,
                {
                    "id": cs_rec.entity_id,
                    "agency_id": cs_rec.payload.agency_id,
                    "caregiver_id": cs_rec.payload.caregiver_id,
                    "skill_id": cs_rec.payload.skill_id,
                    "proficiency": cs_rec.payload.proficiency,
                    "verified_at": cs_rec.payload.verified_at,
                },
            ):
                inserted["caregiver_skills"] += 1

        for cred_rec in dataset.credentials:
            if self._insert_one_ignore_conflict(
                Credential,
                {
                    "id": cred_rec.entity_id,
                    "agency_id": cred_rec.payload.agency_id,
                    "caregiver_id": cred_rec.payload.caregiver_id,
                    "credential_type": cred_rec.payload.credential_type,
                    "credential_number_synthetic": cred_rec.payload.credential_number_synthetic,
                    "status": cred_rec.payload.status,
                    "issued_at": cred_rec.payload.issued_at,
                    "expires_at": cred_rec.payload.expires_at,
                    "invalidated_at": cred_rec.payload.invalidated_at,
                    "invalidation_reason": cred_rec.payload.invalidation_reason,
                    "verification_source": cred_rec.payload.verification_source,
                },
            ):
                inserted["credentials"] += 1

        for av_rec in dataset.availability_windows:
            if self._insert_one_ignore_conflict(
                CaregiverAvailability,
                {
                    "id": av_rec.entity_id,
                    "agency_id": av_rec.payload.agency_id,
                    "caregiver_id": av_rec.payload.caregiver_id,
                    "start_at": av_rec.payload.start_at,
                    "end_at": av_rec.payload.end_at,
                    "availability_status": av_rec.payload.availability_status,
                    "source": av_rec.payload.source,
                },
            ):
                inserted["caregiver_availability"] += 1

        for sh_rec in dataset.shifts:
            if self._insert_one_ignore_conflict(
                Shift,
                {
                    "id": sh_rec.entity_id,
                    "agency_id": sh_rec.payload.agency_id,
                    "client_id": sh_rec.payload.client_id,
                    "external_ref": sh_rec.payload.external_ref,
                    "start_at": sh_rec.payload.start_at,
                    "end_at": sh_rec.payload.end_at,
                    "timezone": sh_rec.payload.timezone,
                    "service_region": sh_rec.payload.service_region,
                    "status": sh_rec.payload.status,
                    "urgency": sh_rec.payload.urgency,
                    "required_staff_count": sh_rec.payload.required_staff_count,
                },
            ):
                inserted["shifts"] += 1

        for sr_rec in dataset.shift_requirements:
            if self._insert_one_ignore_conflict(
                ShiftRequirement,
                {
                    "id": sr_rec.entity_id,
                    "agency_id": sr_rec.payload.agency_id,
                    "shift_id": sr_rec.payload.shift_id,
                    "skill_id": sr_rec.payload.skill_id,
                    "minimum_proficiency": sr_rec.payload.minimum_proficiency,
                    "is_mandatory": sr_rec.payload.is_mandatory,
                },
            ):
                inserted["shift_requirements"] += 1

        for asg_rec in dataset.shift_assignments:
            if self._insert_one_ignore_conflict(
                ShiftAssignment,
                {
                    "id": asg_rec.entity_id,
                    "agency_id": asg_rec.payload.agency_id,
                    "shift_id": asg_rec.payload.shift_id,
                    "caregiver_id": asg_rec.payload.caregiver_id,
                    "status": asg_rec.payload.status,
                    "assignment_start_at": asg_rec.payload.assignment_start_at,
                    "assignment_end_at": asg_rec.payload.assignment_end_at,
                    "proposal_version": asg_rec.payload.proposal_version,
                    "approved_by_actor": asg_rec.payload.approved_by_actor,
                    "approved_at": asg_rec.payload.approved_at,
                    "notes": asg_rec.payload.notes,
                },
            ):
                inserted["shift_assignments"] += 1

        for ev_rec in dataset.shift_events:
            if self._insert_one_ignore_conflict(
                ShiftEvent,
                {
                    "id": ev_rec.entity_id,
                    "agency_id": ev_rec.payload.agency_id,
                    "shift_id": ev_rec.payload.shift_id,
                    "caregiver_id": ev_rec.payload.caregiver_id,
                    "event_type": ev_rec.payload.event_type,
                    "source": ev_rec.payload.source,
                    "idempotency_key": ev_rec.payload.idempotency_key,
                    "actor_id": ev_rec.payload.actor_id,
                    "correlation_id": ev_rec.payload.correlation_id,
                    "event_payload": ev_rec.payload.event_payload,
                    "occurred_at": ev_rec.payload.occurred_at,
                },
            ):
                inserted["shift_events"] += 1

        return inserted
