"""Deterministic data quality and referential integrity validation service."""

from datetime import datetime
from uuid import UUID

from app.schemas.common import ValidationIssue, ValidationReport
from app.simulation.generators.synthetic_data import SyntheticDataset


def _is_tz_aware(dt: datetime) -> bool:
    return dt.tzinfo is not None and dt.utcoffset() is not None


def validate_synthetic_dataset(dataset: SyntheticDataset) -> ValidationReport:
    """Validate referential integrity, agency isolation, intervals, and invariants."""
    issues: list[ValidationIssue] = []
    checked = 0

    agency_ids = {rec.entity_id for rec in dataset.agencies}
    client_agency: dict[UUID, UUID] = {}
    caregiver_agency: dict[UUID, UUID] = {}
    skill_agency: dict[UUID, UUID] = {}
    shift_agency: dict[UUID, UUID] = {}

    for cl in dataset.clients:
        checked += 1
        if cl.payload.agency_id not in agency_ids:
            issues.append(
                ValidationIssue(
                    entity="client",
                    identifier=str(cl.entity_id),
                    rule="agency_fk",
                    message="Client agency_id missing from agencies",
                )
            )
        client_agency[cl.entity_id] = cl.payload.agency_id

    for sk in dataset.skills:
        checked += 1
        if sk.payload.agency_id not in agency_ids:
            issues.append(
                ValidationIssue(
                    entity="skill",
                    identifier=str(sk.entity_id),
                    rule="agency_fk",
                    message="Skill agency_id missing from agencies",
                )
            )
        skill_agency[sk.entity_id] = sk.payload.agency_id

    for cg in dataset.caregivers:
        checked += 1
        if cg.payload.agency_id not in agency_ids:
            issues.append(
                ValidationIssue(
                    entity="caregiver",
                    identifier=str(cg.entity_id),
                    rule="agency_fk",
                    message="Caregiver agency_id missing from agencies",
                )
            )
        if cg.payload.max_weekly_minutes < 0:
            issues.append(
                ValidationIssue(
                    entity="caregiver",
                    identifier=str(cg.entity_id),
                    rule="nonnegative_minutes",
                    message="max_weekly_minutes must be nonnegative",
                )
            )
        caregiver_agency[cg.entity_id] = cg.payload.agency_id

    seen_cg_skills: set[tuple[UUID, UUID]] = set()
    for link in dataset.caregiver_skills:
        checked += 1
        pair = (link.payload.caregiver_id, link.payload.skill_id)
        if pair in seen_cg_skills:
            issues.append(
                ValidationIssue(
                    entity="caregiver_skill",
                    identifier=str(link.entity_id),
                    rule="unique_pair",
                    message="Duplicate caregiver-skill pair",
                )
            )
        seen_cg_skills.add(pair)
        if caregiver_agency.get(link.payload.caregiver_id) != link.payload.agency_id:
            issues.append(
                ValidationIssue(
                    entity="caregiver_skill",
                    identifier=str(link.entity_id),
                    rule="agency_scope",
                    message="Caregiver belongs to another agency",
                )
            )
        if skill_agency.get(link.payload.skill_id) != link.payload.agency_id:
            issues.append(
                ValidationIssue(
                    entity="caregiver_skill",
                    identifier=str(link.entity_id),
                    rule="agency_scope",
                    message="Skill belongs to another agency",
                )
            )

    for cred in dataset.credentials:
        checked += 1
        if not (_is_tz_aware(cred.payload.issued_at) and _is_tz_aware(cred.payload.expires_at)):
            issues.append(
                ValidationIssue(
                    entity="credential",
                    identifier=str(cred.entity_id),
                    rule="tz_aware",
                    message="Credential timestamps must be timezone-aware",
                )
            )
        if cred.payload.expires_at <= cred.payload.issued_at:
            issues.append(
                ValidationIssue(
                    entity="credential",
                    identifier=str(cred.entity_id),
                    rule="date_order",
                    message="Credential expires_at must be after issued_at",
                )
            )
        if caregiver_agency.get(cred.payload.caregiver_id) != cred.payload.agency_id:
            issues.append(
                ValidationIssue(
                    entity="credential",
                    identifier=str(cred.entity_id),
                    rule="agency_scope",
                    message="Credential caregiver belongs to another agency",
                )
            )

    for av in dataset.availability_windows:
        checked += 1
        if not (_is_tz_aware(av.payload.start_at) and _is_tz_aware(av.payload.end_at)):
            issues.append(
                ValidationIssue(
                    entity="availability",
                    identifier=str(av.entity_id),
                    rule="tz_aware",
                    message="Availability timestamps must be timezone-aware",
                )
            )
        if av.payload.end_at <= av.payload.start_at:
            issues.append(
                ValidationIssue(
                    entity="availability",
                    identifier=str(av.entity_id),
                    rule="interval",
                    message="Availability end_at must be after start_at",
                )
            )

    for sh in dataset.shifts:
        checked += 1
        if not (_is_tz_aware(sh.payload.start_at) and _is_tz_aware(sh.payload.end_at)):
            issues.append(
                ValidationIssue(
                    entity="shift",
                    identifier=str(sh.entity_id),
                    rule="tz_aware",
                    message="Shift timestamps must be timezone-aware",
                )
            )
        if sh.payload.end_at <= sh.payload.start_at:
            issues.append(
                ValidationIssue(
                    entity="shift",
                    identifier=str(sh.entity_id),
                    rule="interval",
                    message="Shift end_at must be after start_at",
                )
            )
        if client_agency.get(sh.payload.client_id) != sh.payload.agency_id:
            issues.append(
                ValidationIssue(
                    entity="shift",
                    identifier=str(sh.entity_id),
                    rule="agency_scope",
                    message="Shift client belongs to another agency",
                )
            )
        shift_agency[sh.entity_id] = sh.payload.agency_id

    confirmed_by_cg: dict[UUID, list[tuple[datetime, datetime]]] = {}
    for asg in dataset.shift_assignments:
        checked += 1
        if shift_agency.get(asg.payload.shift_id) != asg.payload.agency_id:
            issues.append(
                ValidationIssue(
                    entity="shift_assignment",
                    identifier=str(asg.entity_id),
                    rule="agency_scope",
                    message="Assignment shift belongs to another agency",
                )
            )
        if caregiver_agency.get(asg.payload.caregiver_id) != asg.payload.agency_id:
            issues.append(
                ValidationIssue(
                    entity="shift_assignment",
                    identifier=str(asg.entity_id),
                    rule="agency_scope",
                    message="Assignment caregiver belongs to another agency",
                )
            )
        if asg.payload.status == "confirmed":
            intervals = confirmed_by_cg.setdefault(asg.payload.caregiver_id, [])
            for ex_s, ex_e in intervals:
                if not (
                    asg.payload.assignment_end_at <= ex_s or asg.payload.assignment_start_at >= ex_e
                ):
                    issues.append(
                        ValidationIssue(
                            entity="shift_assignment",
                            identifier=str(asg.entity_id),
                            rule="no_overlap",
                            message="Overlapping confirmed caregiver assignment detected",
                        )
                    )
            intervals.append((asg.payload.assignment_start_at, asg.payload.assignment_end_at))

    return ValidationReport(valid=len(issues) == 0, checked_records=checked, issues=issues)
