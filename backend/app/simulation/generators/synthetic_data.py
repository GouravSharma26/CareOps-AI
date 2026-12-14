"""Deterministic seeded synthetic data generator for CareOps AI."""

import hashlib
import json
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from app.schemas.agency import AgencyCreate
from app.schemas.availability import AvailabilityCreate
from app.schemas.caregiver import CaregiverCreate
from app.schemas.client import ClientCreate
from app.schemas.credential import CredentialCreate, CredentialStatus
from app.schemas.shift import (
    ShiftAssignmentCreate,
    ShiftCreate,
    ShiftEventCreate,
    ShiftRequirementCreate,
)
from app.schemas.skill import CaregiverSkillCreate, SkillCreate
from app.simulation.profiles.definitions import SeedProfileConfig, get_profile

GENERATOR_VERSION = "1.0.0"
DATASET_VERSION = "synthetic-m1-v1"
DEFAULT_ANCHOR_UTC = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)

_SYNTHETIC_FIRST_NAMES = (
    "Alex",
    "Jordan",
    "Taylor",
    "Morgan",
    "Casey",
    "Riley",
    "Avery",
    "Quinn",
    "Parker",
    "Skyler",
    "Rowan",
    "Drew",
)

_SYNTHETIC_LAST_NAMES = (
    "Rivera",
    "Chen",
    "Patel",
    "Brooks",
    "Kim",
    "Foster",
    "Diaz",
    "Bennett",
    "Hayes",
    "Murphy",
    "Shah",
    "Reed",
)

_SKILL_CATALOG: tuple[tuple[str, str, str], ...] = (
    ("ADL_SUPPORT", "Activities of Daily Living", "Synthetic daily living assistance skill"),
    ("MED_REMINDER", "Medication Reminder", "Non-clinical scheduled reminder support"),
    ("DEMENTIA_CARE", "Memory Care Support", "Structured memory support interaction"),
    ("MOBILITY_TRANSFER", "Mobility & Transfer", "Safe mobility assistance"),
    ("VITALS_MONITOR", "Vitals Observation", "Routine synthetic vitals logging"),
)


def _deterministic_uuid(seed: int, key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"careops-ai:{DATASET_VERSION}:{seed}:{key}")


@dataclass(frozen=True)
class SeedRecord[T]:
    """Generated entity paired with its deterministic UUID."""

    entity_id: UUID
    payload: T


@dataclass(frozen=True)
class SyntheticDataset:
    """Complete deterministic synthetic dataset bundle with provenance and checksum."""

    profile: str
    generator_version: str
    dataset_version: str
    seed: int
    anchor_utc: datetime
    parameters: dict[str, Any]
    checksum: str
    agencies: list[SeedRecord[AgencyCreate]]
    skills: list[SeedRecord[SkillCreate]]
    clients: list[SeedRecord[ClientCreate]]
    caregivers: list[SeedRecord[CaregiverCreate]]
    caregiver_skills: list[SeedRecord[CaregiverSkillCreate]]
    credentials: list[SeedRecord[CredentialCreate]]
    availability_windows: list[SeedRecord[AvailabilityCreate]]
    shifts: list[SeedRecord[ShiftCreate]]
    shift_requirements: list[SeedRecord[ShiftRequirementCreate]]
    shift_assignments: list[SeedRecord[ShiftAssignmentCreate]]
    shift_events: list[SeedRecord[ShiftEventCreate]]

    def counts(self) -> dict[str, int]:
        """Return record counts per entity table."""
        return {
            "agencies": len(self.agencies),
            "skills": len(self.skills),
            "clients": len(self.clients),
            "caregivers": len(self.caregivers),
            "caregiver_skills": len(self.caregiver_skills),
            "credentials": len(self.credentials),
            "caregiver_availability": len(self.availability_windows),
            "shifts": len(self.shifts),
            "shift_requirements": len(self.shift_requirements),
            "shift_assignments": len(self.shift_assignments),
            "shift_events": len(self.shift_events),
        }


def _compute_checksum(items: dict[str, list[SeedRecord[Any]]]) -> str:
    serializable = {
        key: [
            {"id": str(rec.entity_id), "payload": rec.payload.model_dump(mode="json")}
            for rec in records
        ]
        for key, records in items.items()
    }
    canonical = json.dumps(serializable, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def generate_synthetic_dataset(
    *,
    profile_name: str = "small",
    seed: int = 42,
    anchor_utc: datetime = DEFAULT_ANCHOR_UTC,
    profile_override: SeedProfileConfig | None = None,
) -> SyntheticDataset:
    """Generate a reproducible, strictly synthetic operational dataset."""
    cfg = profile_override or get_profile(profile_name)
    rng = random.Random(seed)  # noqa: S311 - deterministic synthetic fixture generation

    agencies: list[SeedRecord[AgencyCreate]] = []
    skills: list[SeedRecord[SkillCreate]] = []
    clients: list[SeedRecord[ClientCreate]] = []
    caregivers: list[SeedRecord[CaregiverCreate]] = []
    caregiver_skills: list[SeedRecord[CaregiverSkillCreate]] = []
    credentials: list[SeedRecord[CredentialCreate]] = []
    availability_windows: list[SeedRecord[AvailabilityCreate]] = []
    shifts: list[SeedRecord[ShiftCreate]] = []
    shift_requirements: list[SeedRecord[ShiftRequirementCreate]] = []
    shift_assignments: list[SeedRecord[ShiftAssignmentCreate]] = []
    shift_events: list[SeedRecord[ShiftEventCreate]] = []

    agency_defs = [
        ("careops-north", "CareOps Synthetic North Agency", "America/New_York"),
        ("careops-south", "CareOps Synthetic South Agency", "America/Chicago"),
        ("careops-west", "CareOps Synthetic West Agency", "America/Los_Angeles"),
    ]

    for a_idx in range(cfg.num_agencies):
        slug, agency_name, tz = agency_defs[a_idx % len(agency_defs)]
        if a_idx >= len(agency_defs):
            slug = f"{slug}-{a_idx + 1}"
            agency_name = f"{agency_name} {a_idx + 1}"
        agency_id = _deterministic_uuid(seed, f"agency:{slug}")
        agencies.append(
            SeedRecord(
                entity_id=agency_id,
                payload=AgencyCreate(
                    slug=slug,
                    name=agency_name,
                    timezone=tz,
                    status="active",
                    settings_json={"synthetic_profile": cfg.name, "seed": seed},
                ),
            )
        )

        agency_skills: list[SeedRecord[SkillCreate]] = []
        for s_code, s_name, s_desc in _SKILL_CATALOG:
            skill_id = _deterministic_uuid(seed, f"{slug}:skill:{s_code}")
            skill_rec = SeedRecord(
                entity_id=skill_id,
                payload=SkillCreate(
                    agency_id=agency_id,
                    code=s_code,
                    name=s_name,
                    description=s_desc,
                ),
            )
            skills.append(skill_rec)
            agency_skills.append(skill_rec)

        agency_clients: list[SeedRecord[ClientCreate]] = []
        for c_idx in range(cfg.clients_per_agency):
            code = f"CL-{a_idx + 1:02d}-{c_idx + 1:04d}"
            region = cfg.regions[c_idx % len(cfg.regions)]
            first = _SYNTHETIC_FIRST_NAMES[(c_idx + a_idx) % len(_SYNTHETIC_FIRST_NAMES)]
            last = _SYNTHETIC_LAST_NAMES[(c_idx * 3 + a_idx) % len(_SYNTHETIC_LAST_NAMES)]
            client_id = _deterministic_uuid(seed, f"{slug}:client:{code}")
            client_rec = SeedRecord(
                entity_id=client_id,
                payload=ClientCreate(
                    agency_id=agency_id,
                    synthetic_code=code,
                    display_name=f"Synthetic Client {first} {last[0]}.",
                    service_region=region,
                    service_address_synthetic=f"{100 + c_idx} Synthetic Ave, {region}",
                    care_notes_category="standard_adl",
                    status="active",
                ),
            )
            clients.append(client_rec)
            agency_clients.append(client_rec)

        agency_caregivers: list[SeedRecord[CaregiverCreate]] = []
        for g_idx in range(cfg.caregivers_per_agency):
            code = f"CG-{a_idx + 1:02d}-{g_idx + 1:04d}"
            region = cfg.regions[g_idx % len(cfg.regions)]
            first = _SYNTHETIC_FIRST_NAMES[(g_idx * 2 + a_idx) % len(_SYNTHETIC_FIRST_NAMES)]
            last = _SYNTHETIC_LAST_NAMES[(g_idx + a_idx * 2) % len(_SYNTHETIC_LAST_NAMES)]
            caregiver_id = _deterministic_uuid(seed, f"{slug}:caregiver:{code}")
            phone = f"+1-555-01{a_idx}{g_idx % 10}-{1000 + g_idx:04d}"
            cg_rec = SeedRecord(
                entity_id=caregiver_id,
                payload=CaregiverCreate(
                    agency_id=agency_id,
                    synthetic_code=code,
                    display_name=f"{first} {last} (Synthetic)",
                    synthetic_phone=phone,
                    status="active",
                    home_region=region,
                    max_weekly_minutes=2400 if g_idx % 4 != 3 else 1200,
                ),
            )
            caregivers.append(cg_rec)
            agency_caregivers.append(cg_rec)

            # Assign 2..4 deterministic skills per caregiver
            chosen_count = 2 + (g_idx % 3)
            chosen_skills = rng.sample(agency_skills, k=min(chosen_count, len(agency_skills)))
            # Ensure first skill (ADL_SUPPORT) is present for most caregivers
            if agency_skills[0] not in chosen_skills and g_idx % 5 != 4:
                chosen_skills[0] = agency_skills[0]
            for s_rec in chosen_skills:
                cs_id = _deterministic_uuid(seed, f"{slug}:cgskill:{code}:{s_rec.payload.code}")
                caregiver_skills.append(
                    SeedRecord(
                        entity_id=cs_id,
                        payload=CaregiverSkillCreate(
                            agency_id=agency_id,
                            caregiver_id=caregiver_id,
                            skill_id=s_rec.entity_id,
                            proficiency=3 + ((g_idx + rng.randint(0, 2)) % 3),
                            verified_at=anchor_utc - timedelta(days=30),
                        ),
                    )
                )

            # Credentials: include valid, expired, invalidated, and one missing-credential case
            if g_idx % 7 != 6:
                cpr_expired = g_idx % 5 == 2
                cpr_revoked = g_idx % 6 == 5
                cpr_status: CredentialStatus = (
                    "expired" if cpr_expired else ("revoked" if cpr_revoked else "valid")
                )
                cpr_issued = anchor_utc - timedelta(days=400)
                cpr_expires = (
                    anchor_utc - timedelta(days=15)
                    if cpr_expired
                    else anchor_utc + timedelta(days=180)
                )
                cred_id = _deterministic_uuid(seed, f"{slug}:cred:{code}:CPR")
                credentials.append(
                    SeedRecord(
                        entity_id=cred_id,
                        payload=CredentialCreate(
                            agency_id=agency_id,
                            caregiver_id=caregiver_id,
                            credential_type="CPR_FIRST_AID",
                            credential_number_synthetic=f"SYN-CPR-{a_idx + 1}-{g_idx + 1:04d}",
                            status=cpr_status,
                            issued_at=cpr_issued,
                            expires_at=cpr_expires,
                            invalidated_at=(
                                anchor_utc - timedelta(days=5) if cpr_revoked else None
                            ),
                            invalidation_reason=(
                                "Synthetic audit revocation test case" if cpr_revoked else None
                            ),
                            verification_source="synthetic_registry",
                        ),
                    )
                )

                bg_id = _deterministic_uuid(seed, f"{slug}:cred:{code}:BG")
                credentials.append(
                    SeedRecord(
                        entity_id=bg_id,
                        payload=CredentialCreate(
                            agency_id=agency_id,
                            caregiver_id=caregiver_id,
                            credential_type="BACKGROUND_CHECK",
                            credential_number_synthetic=f"SYN-BG-{a_idx + 1}-{g_idx + 1:04d}",
                            status="valid",
                            issued_at=anchor_utc - timedelta(days=120),
                            expires_at=anchor_utc + timedelta(days=245),
                            verification_source="synthetic_registry",
                        ),
                    )
                )

            # Availability windows over next 3 days (non-overlapping per caregiver)
            for day_offset in range(3):
                win_start = anchor_utc + timedelta(days=day_offset, hours=(g_idx % 2) * 2)
                win_end = win_start + timedelta(hours=10)
                av_id = _deterministic_uuid(seed, f"{slug}:avail:{code}:d{day_offset}")
                availability_windows.append(
                    SeedRecord(
                        entity_id=av_id,
                        payload=AvailabilityCreate(
                            agency_id=agency_id,
                            caregiver_id=caregiver_id,
                            start_at=win_start,
                            end_at=win_end,
                            availability_status="available",
                            source="synthetic_seed",
                        ),
                    )
                )

        # Track confirmed caregiver intervals so generated confirmed assignments never overlap
        confirmed_intervals: dict[UUID, list[tuple[datetime, datetime]]] = {
            cg.entity_id: [] for cg in agency_caregivers
        }

        for sh_idx in range(cfg.shifts_per_agency):
            client_rec = agency_clients[sh_idx % len(agency_clients)]
            day_offset = sh_idx % 3
            hour_slot = 1 + (sh_idx // 3) * 4
            shift_start = anchor_utc + timedelta(days=day_offset, hours=hour_slot % 12)
            shift_end = shift_start + timedelta(hours=3)
            is_multi_staff = sh_idx < cfg.multi_staff_shifts_per_agency
            is_cancelled = (
                cfg.multi_staff_shifts_per_agency
                <= sh_idx
                < cfg.multi_staff_shifts_per_agency + cfg.cancelled_shifts_per_agency
            )
            required_staff = 2 if is_multi_staff else 1
            ext_ref = f"SH-{a_idx + 1:02d}-{sh_idx + 1:04d}"
            shift_id = _deterministic_uuid(seed, f"{slug}:shift:{ext_ref}")

            shift_status = "uncovered" if is_cancelled else "assigned"
            urgency = "high" if is_cancelled else ("medium" if sh_idx % 2 == 0 else "low")
            shifts.append(
                SeedRecord(
                    entity_id=shift_id,
                    payload=ShiftCreate(
                        agency_id=agency_id,
                        client_id=client_rec.entity_id,
                        external_ref=ext_ref,
                        start_at=shift_start,
                        end_at=shift_end,
                        timezone=tz,
                        service_region=client_rec.payload.service_region,
                        status=shift_status,
                        urgency=urgency,
                        required_staff_count=required_staff,
                    ),
                )
            )

            # Mandatory ADL_SUPPORT requirement
            req_id = _deterministic_uuid(seed, f"{slug}:sreq:{ext_ref}:0")
            shift_requirements.append(
                SeedRecord(
                    entity_id=req_id,
                    payload=ShiftRequirementCreate(
                        agency_id=agency_id,
                        shift_id=shift_id,
                        skill_id=agency_skills[0].entity_id,
                        minimum_proficiency=2,
                        is_mandatory=True,
                    ),
                )
            )

            # Assign non-overlapping caregivers or record cancellation event for recovery shifts
            if is_cancelled:
                cancelling_cg = agency_caregivers[sh_idx % len(agency_caregivers)]
                assign_id = _deterministic_uuid(seed, f"{slug}:assign:{ext_ref}:cancelled")
                shift_assignments.append(
                    SeedRecord(
                        entity_id=assign_id,
                        payload=ShiftAssignmentCreate(
                            agency_id=agency_id,
                            shift_id=shift_id,
                            caregiver_id=cancelling_cg.entity_id,
                            status="cancelled",
                            assignment_start_at=shift_start,
                            assignment_end_at=shift_end,
                            notes="Synthetic caregiver cancellation scenario",
                        ),
                    )
                )
                ev_id = _deterministic_uuid(seed, f"{slug}:event:{ext_ref}:cancel")
                shift_events.append(
                    SeedRecord(
                        entity_id=ev_id,
                        payload=ShiftEventCreate(
                            agency_id=agency_id,
                            shift_id=shift_id,
                            caregiver_id=cancelling_cg.entity_id,
                            event_type="caregiver_cancellation",
                            source="synthetic_seed",
                            idempotency_key=f"seed-{seed}-{ext_ref}-cancel",
                            actor_id=cancelling_cg.payload.synthetic_code,
                            correlation_id=f"seed-corr-{seed}-{ext_ref}",
                            event_payload={"reason": "synthetic_unavailable", "seed": seed},
                            occurred_at=anchor_utc - timedelta(hours=1),
                        ),
                    )
                )
            else:
                assigned_count = 0
                for offset in range(len(agency_caregivers)):
                    if assigned_count >= required_staff:
                        break
                    cg_rec = agency_caregivers[(sh_idx + offset) % len(agency_caregivers)]
                    existing = confirmed_intervals[cg_rec.entity_id]
                    overlaps = any(
                        not (shift_end <= ex_s or shift_start >= ex_e) for ex_s, ex_e in existing
                    )
                    if overlaps:
                        continue
                    existing.append((shift_start, shift_end))
                    assign_id = _deterministic_uuid(
                        seed, f"{slug}:assign:{ext_ref}:{assigned_count}"
                    )
                    shift_assignments.append(
                        SeedRecord(
                            entity_id=assign_id,
                            payload=ShiftAssignmentCreate(
                                agency_id=agency_id,
                                shift_id=shift_id,
                                caregiver_id=cg_rec.entity_id,
                                status="confirmed",
                                assignment_start_at=shift_start,
                                assignment_end_at=shift_end,
                                proposal_version=1,
                                approved_by_actor="synthetic_coordinator",
                                approved_at=anchor_utc - timedelta(days=1),
                                notes="Confirmed synthetic baseline assignment",
                            ),
                        )
                    )
                    assigned_count += 1

    params = {
        "profile": cfg.name,
        "num_agencies": cfg.num_agencies,
        "clients_per_agency": cfg.clients_per_agency,
        "caregivers_per_agency": cfg.caregivers_per_agency,
        "shifts_per_agency": cfg.shifts_per_agency,
        "multi_staff_shifts_per_agency": cfg.multi_staff_shifts_per_agency,
        "cancelled_shifts_per_agency": cfg.cancelled_shifts_per_agency,
        "regions": list(cfg.regions),
        "anchor_utc": anchor_utc.isoformat(),
    }
    checksum = _compute_checksum(
        {
            "agencies": agencies,
            "skills": skills,
            "clients": clients,
            "caregivers": caregivers,
            "caregiver_skills": caregiver_skills,
            "credentials": credentials,
            "caregiver_availability": availability_windows,
            "shifts": shifts,
            "shift_requirements": shift_requirements,
            "shift_assignments": shift_assignments,
            "shift_events": shift_events,
        }
    )

    return SyntheticDataset(
        profile=cfg.name,
        generator_version=GENERATOR_VERSION,
        dataset_version=DATASET_VERSION,
        seed=seed,
        anchor_utc=anchor_utc,
        parameters=params,
        checksum=checksum,
        agencies=agencies,
        skills=skills,
        clients=clients,
        caregivers=caregivers,
        caregiver_skills=caregiver_skills,
        credentials=credentials,
        availability_windows=availability_windows,
        shifts=shifts,
        shift_requirements=shift_requirements,
        shift_assignments=shift_assignments,
        shift_events=shift_events,
    )
