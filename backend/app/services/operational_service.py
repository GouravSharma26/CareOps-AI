"""Agency-scoped operational services with optimistic concurrency and safe DB error mapping."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.agency import Agency
from app.models.availability import CaregiverAvailability
from app.models.base import utc_now
from app.models.caregiver import Caregiver
from app.models.client import Client
from app.models.credential import Credential
from app.models.shift import Shift, ShiftAssignment, ShiftRequirement
from app.models.shift_event import ShiftEvent
from app.models.skill import Skill
from app.repositories.agency_repository import AgencyRepository
from app.repositories.caregiver_repository import CaregiverRepository
from app.repositories.client_repository import ClientRepository
from app.repositories.event_repository import EventRepository
from app.repositories.scheduling_repository import SchedulingRepository
from app.repositories.shift_repository import ShiftRepository
from app.schemas.agency import AgencyUpdate
from app.schemas.availability import AvailabilityCreate, AvailabilityStatus
from app.schemas.caregiver import CaregiverCreate, CaregiverStatus
from app.schemas.client import ClientCreate, ClientStatus
from app.schemas.credential import CredentialCreate
from app.schemas.shift import ShiftAssignmentCreate, ShiftCreate, ShiftRequirementCreate
from app.schemas.skill import SkillCreate
from app.services.errors import ConflictError, NotFoundError


class OperationalService:
    """Transactional, strictly agency-scoped domain operations."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._agencies = AgencyRepository(session)
        self._clients = ClientRepository(session)
        self._caregivers = CaregiverRepository(session)
        self._shifts = ShiftRepository(session)
        self._events = EventRepository(session)

    # ------------------------------------------------------------------
    # Agencies
    # ------------------------------------------------------------------

    def get_my_agency(self, agency_id: UUID) -> Agency:
        """Fetch the authenticated user's agency."""
        agency = self._agencies.get_by_id(agency_id)
        if agency is None:
            raise NotFoundError("Agency not found")
        return agency

    def update_my_agency(self, agency_id: UUID, payload: AgencyUpdate) -> Agency:
        """Update allowed settings on the authenticated user's agency."""
        sched_repo = SchedulingRepository(self._session)
        agency = sched_repo.lock_agency_for_update(agency_id=agency_id)
        if agency is None:
            raise NotFoundError("Agency not found")
        prev_tz = agency.timezone
        prev_settings = dict(agency.settings_json or {})
        self._agencies.update(
            agency,
            name=payload.name,
            timezone=payload.timezone,
            status=payload.status,
            settings_json=payload.settings_json,
        )
        if agency.timezone != prev_tz or dict(agency.settings_json or {}) != prev_settings:
            sched_repo.supersede_active_recommendations_for_agency(agency_id=agency_id)
        self._commit_or_conflict("Agency update conflicts with existing data")
        self._session.refresh(agency)
        return agency

    # ------------------------------------------------------------------
    # Clients
    # ------------------------------------------------------------------

    def list_clients(
        self,
        agency_id: UUID,
        *,
        status: ClientStatus | None = None,
        service_region: str | None = None,
        search: str | None = None,
        sort_by: Literal["synthetic_code", "display_name", "created_at", "service_region"] = (
            "synthetic_code"
        ),
        sort_order: Literal["asc", "desc"] = "asc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Client], int]:
        """List clients scoped to `agency_id`."""
        return self._clients.list_and_count_for_agency(
            agency_id,
            status=status,
            service_region=service_region,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    def create_client(self, payload: ClientCreate) -> Client:
        """Create an agency-scoped client."""
        client = self._clients.create(payload)
        self._commit_or_conflict("Client with this synthetic_code already exists in the agency")
        self._session.refresh(client)
        return client

    def get_client(self, *, agency_id: UUID, client_id: UUID) -> Client:
        """Fetch a single agency-scoped client."""
        client = self._clients.get_by_id(agency_id=agency_id, client_id=client_id)
        if client is None:
            raise NotFoundError("Client not found")
        return client

    def update_client(
        self,
        *,
        agency_id: UUID,
        client_id: UUID,
        display_name: str | None = None,
        service_region: str | None = None,
        service_address_synthetic: str | None = None,
        care_notes_category: str | None = None,
        status: ClientStatus | None = None,
    ) -> Client:
        """Update mutable fields on an agency-scoped client."""
        client = self.get_client(agency_id=agency_id, client_id=client_id)
        self._clients.update(
            client,
            display_name=display_name,
            service_region=service_region,
            service_address_synthetic=service_address_synthetic,
            care_notes_category=care_notes_category,
            status=status,
        )
        self._commit_or_conflict("Client update conflicted with database constraints")
        self._session.refresh(client)
        return client

    # ------------------------------------------------------------------
    # Caregivers
    # ------------------------------------------------------------------

    def list_caregivers(
        self,
        agency_id: UUID,
        *,
        status: CaregiverStatus | None = None,
        home_region: str | None = None,
        search: str | None = None,
        sort_by: Literal["synthetic_code", "display_name", "created_at", "home_region"] = (
            "synthetic_code"
        ),
        sort_order: Literal["asc", "desc"] = "asc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Caregiver], int]:
        """List caregivers scoped to `agency_id`."""
        return self._caregivers.list_and_count_for_agency(
            agency_id,
            status=status,
            home_region=home_region,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    def create_caregiver(self, payload: CaregiverCreate) -> Caregiver:
        """Create an agency-scoped caregiver."""
        caregiver = self._caregivers.create(payload)
        self._commit_or_conflict("Caregiver with this synthetic_code already exists in the agency")
        self._session.refresh(caregiver)
        return caregiver

    def get_caregiver(self, *, agency_id: UUID, caregiver_id: UUID) -> Caregiver:
        """Fetch an agency-scoped caregiver."""
        caregiver = self._caregivers.get_by_id(agency_id=agency_id, caregiver_id=caregiver_id)
        if caregiver is None:
            raise NotFoundError("Caregiver not found")
        return caregiver

    def update_caregiver(
        self,
        *,
        agency_id: UUID,
        caregiver_id: UUID,
        expected_version: int,
        display_name: str | None = None,
        synthetic_phone: str | None = None,
        status: CaregiverStatus | None = None,
        home_region: str | None = None,
        max_weekly_minutes: int | None = None,
    ) -> Caregiver:
        """Update caregiver fields via atomic DB conditional `WHERE version = expected_version`."""
        current = self.get_caregiver(agency_id=agency_id, caregiver_id=caregiver_id)
        if current.version != expected_version:
            raise ConflictError(
                f"Caregiver version conflict: expected {expected_version}, found {current.version}"
            )

        values: dict[str, Any] = {
            "version": Caregiver.version + 1,
            "updated_at": utc_now(),
        }
        if display_name is not None:
            values["display_name"] = display_name
        if synthetic_phone is not None:
            values["synthetic_phone"] = synthetic_phone
        if status is not None:
            values["status"] = status
        if home_region is not None:
            values["home_region"] = home_region
        if max_weekly_minutes is not None:
            values["max_weekly_minutes"] = max_weekly_minutes

        stmt = (
            update(Caregiver)
            .where(
                Caregiver.id == caregiver_id,
                Caregiver.agency_id == agency_id,
                Caregiver.version == expected_version,
            )
            .values(**values)
            .returning(Caregiver)
        )
        updated = self._execute_conditional_update(
            stmt,
            model_type=Caregiver,
            conflict_message="Caregiver update conflicted with database constraints",
        )
        if updated is None:
            raise ConflictError(
                f"Caregiver version conflict: expected {expected_version} was concurrently modified"
            )
        self._session.commit()
        return updated

    # ------------------------------------------------------------------
    # Skills & Credentials
    # ------------------------------------------------------------------

    def list_skills(
        self,
        agency_id: UUID,
        *,
        search: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Skill], int]:
        """List agency-scoped skill definitions."""
        return self._caregivers.list_skills_for_agency(
            agency_id, search=search, limit=limit, offset=offset
        )

    def create_skill(self, payload: SkillCreate) -> Skill:
        """Create an agency-scoped skill definition."""
        skill = self._caregivers.create_skill(payload)
        self._commit_or_conflict("Skill with this code already exists in the agency")
        self._session.refresh(skill)
        return skill

    def list_credentials(
        self,
        *,
        agency_id: UUID,
        caregiver_id: UUID,
        status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Credential], int]:
        """List credentials for an agency-scoped caregiver."""
        self.get_caregiver(agency_id=agency_id, caregiver_id=caregiver_id)
        return self._caregivers.list_credentials_for_caregiver(
            agency_id=agency_id,
            caregiver_id=caregiver_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    def create_credential(self, payload: CredentialCreate) -> Credential:
        """Create a credential for an existing agency-scoped caregiver."""
        self.get_caregiver(agency_id=payload.agency_id, caregiver_id=payload.caregiver_id)
        credential = self._caregivers.create_credential(payload)
        self._commit_or_conflict(
            "Credential with this type and synthetic number already exists for caregiver"
        )
        self._session.refresh(credential)
        return credential

    # ------------------------------------------------------------------
    # Availability
    # ------------------------------------------------------------------

    def list_availability(
        self,
        *,
        agency_id: UUID,
        caregiver_id: UUID,
        availability_status: AvailabilityStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[CaregiverAvailability], int]:
        """List availability windows for an agency-scoped caregiver."""
        self.get_caregiver(agency_id=agency_id, caregiver_id=caregiver_id)
        return self._caregivers.list_availability_and_count(
            agency_id=agency_id,
            caregiver_id=caregiver_id,
            availability_status=availability_status,
            limit=limit,
            offset=offset,
        )

    def create_availability(self, payload: AvailabilityCreate) -> CaregiverAvailability:
        """Create an availability window for an agency-scoped caregiver."""
        self.get_caregiver(agency_id=payload.agency_id, caregiver_id=payload.caregiver_id)
        window = self._caregivers.add_availability(payload)
        self._commit_or_conflict("Duplicate availability window already exists for caregiver")
        self._session.refresh(window)
        return window

    def update_availability(
        self,
        *,
        agency_id: UUID,
        availability_id: UUID,
        expected_version: int,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        availability_status: AvailabilityStatus | None = None,
        source: str | None = None,
    ) -> CaregiverAvailability:
        """Update availability window via atomic DB `WHERE version = expected_version`."""
        window = self._caregivers.get_availability_by_id(
            agency_id=agency_id, availability_id=availability_id
        )
        if window is None:
            raise NotFoundError("Availability window not found")
        if window.version != expected_version:
            raise ConflictError(
                f"Availability version conflict: expected {expected_version}, "
                f"found {window.version}"
            )

        new_start = start_at if start_at is not None else window.start_at
        new_end = end_at if end_at is not None else window.end_at
        if new_end <= new_start:
            raise ConflictError("Availability end_at must be strictly after start_at")

        values: dict[str, Any] = {
            "start_at": new_start,
            "end_at": new_end,
            "version": CaregiverAvailability.version + 1,
            "updated_at": utc_now(),
        }
        if availability_status is not None:
            values["availability_status"] = availability_status
        if source is not None:
            values["source"] = source

        stmt = (
            update(CaregiverAvailability)
            .where(
                CaregiverAvailability.id == availability_id,
                CaregiverAvailability.agency_id == agency_id,
                CaregiverAvailability.version == expected_version,
            )
            .values(**values)
            .returning(CaregiverAvailability)
        )
        updated = self._execute_conditional_update(
            stmt,
            model_type=CaregiverAvailability,
            conflict_message="Availability update conflicts with an existing window",
        )
        if updated is None:
            raise ConflictError(
                f"Availability version conflict: expected {expected_version} "
                "was concurrently modified"
            )
        self._session.commit()
        return updated

    # ------------------------------------------------------------------
    # Shifts & Events
    # ------------------------------------------------------------------

    def list_shifts(
        self,
        agency_id: UUID,
        *,
        status: str | None = None,
        urgency: str | None = None,
        service_region: str | None = None,
        client_id: UUID | None = None,
        start_from: datetime | None = None,
        start_to: datetime | None = None,
        search: str | None = None,
        sort_by: Literal["start_at", "created_at", "urgency", "status"] = "start_at",
        sort_order: Literal["asc", "desc"] = "asc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Shift], int]:
        """List shifts scoped to `agency_id`."""
        return self._shifts.list_and_count_for_agency(
            agency_id,
            status=status,
            urgency=urgency,
            service_region=service_region,
            client_id=client_id,
            start_from=start_from,
            start_to=start_to,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    def create_shift(self, payload: ShiftCreate) -> Shift:
        """Create an agency-scoped shift after verifying client ownership."""
        self.get_client(agency_id=payload.agency_id, client_id=payload.client_id)
        shift = self._shifts.create(payload)
        self._commit_or_conflict("Shift with this external_ref already exists in the agency")
        self._session.refresh(shift)
        return shift

    def get_shift(self, *, agency_id: UUID, shift_id: UUID) -> Shift:
        """Fetch an agency-scoped shift."""
        shift = self._shifts.get_by_id(agency_id=agency_id, shift_id=shift_id)
        if shift is None:
            raise NotFoundError("Shift not found")
        return shift

    def get_shift_details(
        self, *, agency_id: UUID, shift_id: UUID
    ) -> tuple[Shift, list[ShiftRequirement], list[ShiftAssignment]]:
        """Fetch an agency-scoped shift together with its requirements and assignments."""
        shift = self.get_shift(agency_id=agency_id, shift_id=shift_id)
        requirements = self._shifts.list_requirements(agency_id=agency_id, shift_id=shift_id)
        assignments = self._shifts.list_assignments_for_shift(
            agency_id=agency_id, shift_id=shift_id
        )
        return shift, requirements, assignments

    def create_shift_assignment(self, payload: ShiftAssignmentCreate) -> ShiftAssignment:
        """Create a shift assignment scoped to `payload.agency_id` while locking target shift."""
        shift = self._shifts.get_by_id_for_update(
            agency_id=payload.agency_id, shift_id=payload.shift_id
        )
        if shift is None:
            raise NotFoundError("Shift not found")
        if shift.status in ("archived", "cancelled", "completed"):
            raise ConflictError(f"Cannot assign caregiver to shift in status '{shift.status}'")
        self.get_caregiver(agency_id=payload.agency_id, caregiver_id=payload.caregiver_id)
        assignment = self._shifts.create_assignment(payload)
        self._commit_or_conflict("Assignment violates schedule overlap or active pair constraints")
        self._session.refresh(assignment)
        return assignment

    def add_shift_requirement(self, payload: ShiftRequirementCreate) -> ShiftRequirement:
        """Attach a skill requirement to an agency-scoped shift."""
        self.get_shift(agency_id=payload.agency_id, shift_id=payload.shift_id)
        skill = self._session.scalar(
            select(Skill).where(Skill.id == payload.skill_id, Skill.agency_id == payload.agency_id)
        )
        if skill is None:
            raise NotFoundError("Skill not found")
        req = self._shifts.add_requirement(payload)
        SchedulingRepository(self._session).supersede_active_recommendations(
            agency_id=payload.agency_id, shift_id=payload.shift_id
        )
        self._commit_or_conflict("Skill requirement already exists on this shift")
        self._session.refresh(req)
        return req

    def update_shift(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        expected_version: int,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        timezone: str | None = None,
        service_region: str | None = None,
        status: str | None = None,
        urgency: str | None = None,
        required_staff_count: int | None = None,
    ) -> Shift:
        """Update mutable shift fields via atomic DB `WHERE version = expected_version`."""
        shift = self.get_shift(agency_id=agency_id, shift_id=shift_id)
        if shift.version != expected_version:
            raise ConflictError(
                f"Shift version conflict: expected {expected_version}, found {shift.version}"
            )
        if shift.status == "archived" and status != "archived":
            raise ConflictError("Archived shifts cannot be modified")

        new_start = start_at if start_at is not None else shift.start_at
        new_end = end_at if end_at is not None else shift.end_at
        if new_end <= new_start:
            raise ConflictError("Shift end_at must be strictly after start_at")

        values: dict[str, Any] = {
            "start_at": new_start,
            "end_at": new_end,
            "version": Shift.version + 1,
            "updated_at": utc_now(),
        }
        if timezone is not None:
            values["timezone"] = timezone
        if service_region is not None:
            values["service_region"] = service_region
        if status is not None:
            values["status"] = status
        if urgency is not None:
            values["urgency"] = urgency
        if required_staff_count is not None:
            values["required_staff_count"] = required_staff_count

        stmt = (
            update(Shift)
            .where(
                Shift.id == shift_id,
                Shift.agency_id == agency_id,
                Shift.version == expected_version,
            )
            .values(**values)
            .returning(Shift)
        )
        updated = self._execute_conditional_update(
            stmt,
            model_type=Shift,
            conflict_message="Shift update conflicted with database constraints",
        )
        if updated is None:
            raise ConflictError(
                f"Shift version conflict: expected {expected_version} was concurrently modified"
            )
        self._session.commit()
        return updated

    def archive_shift(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        expected_version: int | None = None,
    ) -> Shift:
        """Soft-archive a shift atomically without destroying historical ShiftEvent rows."""
        shift = self.get_shift(agency_id=agency_id, shift_id=shift_id)
        target_version = expected_version if expected_version is not None else shift.version
        if shift.version != target_version:
            raise ConflictError(
                f"Shift version conflict: expected {target_version}, found {shift.version}"
            )
        if shift.status == "archived":
            return shift

        active_assignments = [
            item
            for item in self._shifts.list_assignments_for_shift(
                agency_id=agency_id, shift_id=shift_id
            )
            if item.status in ("proposed", "confirmed")
        ]
        if active_assignments:
            raise ConflictError(
                "Cannot archive a shift with active proposed or confirmed assignments"
            )

        stmt = (
            update(Shift)
            .where(
                Shift.id == shift_id,
                Shift.agency_id == agency_id,
                Shift.version == target_version,
            )
            .values(status="archived", version=Shift.version + 1, updated_at=utc_now())
            .returning(Shift)
        )
        updated = self._execute_conditional_update(
            stmt,
            model_type=Shift,
            conflict_message="Failed to archive shift due to concurrent update",
        )
        if updated is None:
            raise ConflictError(
                f"Shift version conflict: expected {target_version} was concurrently modified"
            )
        self._session.commit()
        return updated

    def list_shift_events(
        self,
        *,
        agency_id: UUID,
        shift_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ShiftEvent], int]:
        """List immutable shift events for an agency-scoped shift."""
        self.get_shift(agency_id=agency_id, shift_id=shift_id)
        return self._events.list_and_count_for_shift(
            agency_id=agency_id, shift_id=shift_id, limit=limit, offset=offset
        )

    def get_event(self, *, agency_id: UUID, event_id: UUID) -> ShiftEvent:
        """Fetch an immutable shift event strictly scoped to `agency_id`."""
        event = self._events.get_by_id(agency_id=agency_id, event_id=event_id)
        if event is None:
            raise NotFoundError("Shift event not found")
        return event

    def count_events_for_agency(self, agency_id: UUID) -> int:
        """Count recorded immutable events within `agency_id`."""
        return self._events.count_for_agency(agency_id)

    def _execute_conditional_update[ModelT](
        self, stmt: Any, *, model_type: type[ModelT], conflict_message: str
    ) -> ModelT | None:
        try:
            row = self._session.scalar(
                stmt,
                execution_options={"populate_existing": True},
            )
            if row is not None and not isinstance(row, model_type):
                raise TypeError(f"Expected {model_type.__name__}, got {type(row).__name__}")
            return row
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(conflict_message) from exc

    def _commit_or_conflict(self, conflict_message: str) -> None:
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(conflict_message) from exc

    def ensure_payload_safe_dict(self, data: dict[str, Any]) -> dict[str, Any]:
        """Shallow helper preserving plain dict semantics."""
        return dict(data)
