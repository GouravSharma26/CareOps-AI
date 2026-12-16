"""Application service managing Milestone 5 simulated offers & caregiver reply routing."""

from datetime import timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.communication import (
    CommunicationAgent,
    OfferDraftInput,
    ResponseClassificationInput,
)
from app.infrastructure.config import Settings
from app.llm.gateway import LLMGateway
from app.models.base import utc_now
from app.models.offer import CaregiverResponse, Offer
from app.models.workflow import AgentExecution, WorkflowRun, WorkflowTask
from app.observability.privacy import sanitize_simulator_text
from app.repositories.agency_repository import AgencyRepository
from app.repositories.caregiver_repository import CaregiverRepository
from app.repositories.offer_repository import OfferRepository
from app.repositories.scheduling_repository import SchedulingRepository
from app.repositories.shift_repository import ShiftRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.offer import (
    CaregiverResponseRead,
    ClarificationNextAction,
    ClarificationResolutionRequest,
    DispatchOfferRequest,
    ExpireOfferRequest,
    OfferClarificationOutcomeResponse,
    OfferDetailResponse,
    OfferExpirationOutcomeResponse,
    OfferNextAction,
    OfferRead,
    OfferSimulationOutcomeResponse,
    SimulateCaregiverResponseRequest,
)
from app.services.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError

ELIGIBLE_WORKFLOW_STATUSES_FOR_OFFER = frozenset(
    {"proposal_ready", "offer_drafted", "response_received"}
)
ACTIVE_PENDING_OFFER_STATUSES = frozenset({"drafted", "sent_simulated"})
DEFAULT_MAX_OFFER_ATTEMPTS = 3


class OfferService:
    """Orchestrates simulated caregiver offers without auto-confirming ShiftAssignments."""

    def __init__(
        self,
        session: Session,
        *,
        settings: Settings | None = None,
        llm_gateway: LLMGateway | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._llm = llm_gateway
        self._offers = OfferRepository(session)
        self._workflows = WorkflowRepository(session)
        self._shifts = ShiftRepository(session)
        self._caregivers = CaregiverRepository(session)
        self._agencies = AgencyRepository(session)
        self._scheduling = SchedulingRepository(session)

    def _ensure_simulator_mode(self) -> None:
        if self._settings is not None and not self._settings.simulator_mode:
            raise ForbiddenError(
                "Real outbound communication is disabled; simulator_mode=true is required"
            )

    def _build_communication_agent(self) -> CommunicationAgent:
        gateway = self._llm
        if gateway is None and self._settings is not None:
            gateway = LLMGateway(settings=self._settings)
        return CommunicationAgent(llm_gateway=gateway)

    def _ranked_eligible_candidate_ids(
        self,
        *,
        agency_id: UUID,
        recommendation_id: UUID | None,
    ) -> list[UUID]:
        if recommendation_id is None:
            return []
        recommendation = self._scheduling.get_recommendation_by_id(
            agency_id=agency_id,
            recommendation_id=recommendation_id,
        )
        if recommendation is None:
            return []

        payload = recommendation.recommendations_json or {}
        ordered_ids: list[UUID] = []
        seen: set[UUID] = set()
        for bucket in (
            "selected",
            "alternatives",
            "selected_allocations",
            "ranked_alternatives",
        ):
            entries = payload.get(bucket) or []
            if not isinstance(entries, list):
                continue
            for item in entries:
                if not isinstance(item, dict):
                    continue
                raw_id = item.get("caregiver_id")
                if not raw_id:
                    continue
                try:
                    cid = UUID(str(raw_id))
                except ValueError:
                    continue
                if cid not in seen:
                    seen.add(cid)
                    ordered_ids.append(cid)
        return ordered_ids

    def _untried_candidate_ids(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        recommendation_id: UUID | None,
    ) -> list[UUID]:
        ranked = self._ranked_eligible_candidate_ids(
            agency_id=agency_id,
            recommendation_id=recommendation_id,
        )
        existing_offers = self._offers.list_by_workflow(
            agency_id=agency_id,
            workflow_id=workflow_id,
        )
        tried_ids = {offer.caregiver_id for offer in existing_offers}
        return [cid for cid in ranked if cid not in tried_ids]

    def _create_offer_in_current_tx(
        self,
        *,
        agency_id: UUID,
        workflow: WorkflowRun,
        payload: DispatchOfferRequest,
        actor_id: str,
        correlation_id: str | None,
    ) -> Offer:
        """Select eligible untried candidate, draft offer, and persist in current transaction."""
        untried = self._untried_candidate_ids(
            agency_id=agency_id,
            workflow_id=workflow.id,
            recommendation_id=workflow.recommendation_id,
        )
        attempt_number = self._offers.next_attempt_number(
            agency_id=agency_id,
            workflow_id=workflow.id,
        )

        if attempt_number > payload.max_offer_attempts or not untried:
            prev_status = workflow.status
            workflow.status = "all_offers_exhausted"
            workflow.current_node = "communication"
            self._workflows.record_event(
                agency_id=agency_id,
                workflow_id=workflow.id,
                event_type="OFFERS_EXHAUSTED",
                from_state=prev_status,
                to_state="all_offers_exhausted",
                node_name="communication",
                summary=(
                    "No remaining eligible candidates or offer attempts within "
                    f"max_offer_attempts={payload.max_offer_attempts}"
                ),
                payload_json={
                    "attempt_number": attempt_number - 1,
                    "max_offer_attempts": payload.max_offer_attempts,
                    "untried_candidate_count": len(untried),
                },
                correlation_id=correlation_id,
            )
            self._session.commit()
            raise ConflictError(
                "All eligible ranked candidates or offer attempts are exhausted",
                details={
                    "workflow_status": "all_offers_exhausted",
                    "attempt_number": attempt_number - 1,
                    "max_offer_attempts": payload.max_offer_attempts,
                },
            )

        if payload.caregiver_id is not None:
            ranked_all = self._ranked_eligible_candidate_ids(
                agency_id=agency_id,
                recommendation_id=workflow.recommendation_id,
            )
            if payload.caregiver_id not in ranked_all:
                raise BadRequestError(
                    "Requested caregiver_id is not in the workflow's eligible recommendation pool"
                )
            if payload.caregiver_id not in untried:
                raise ConflictError(
                    "Requested caregiver_id already received an offer for this workflow"
                )
            target_caregiver_id = payload.caregiver_id
        else:
            target_caregiver_id = untried[0]

        shift = self._shifts.get_by_id(agency_id=agency_id, shift_id=workflow.shift_id)
        if shift is None:
            raise NotFoundError("Shift linked to workflow was not found")
        if shift.status in {"cancelled", "archived", "completed"}:
            raise ConflictError(
                f"Cannot dispatch offer for shift in terminal status '{shift.status}'"
            )

        caregiver = self._caregivers.get_by_id(
            agency_id=agency_id,
            caregiver_id=target_caregiver_id,
        )
        if caregiver is None or caregiver.status != "active":
            raise ConflictError("Selected candidate caregiver is inactive or unavailable")

        agency = self._agencies.get_by_id(agency_id=agency_id)
        agency_tz = agency.timezone if agency is not None else shift.timezone

        now = utc_now()
        expires_at = now + timedelta(minutes=payload.expires_in_minutes)
        agent = self._build_communication_agent()
        draft_input = OfferDraftInput(
            agency_id=agency_id,
            workflow_id=str(workflow.id),
            shift_id=shift.id,
            shift_external_ref=shift.external_ref,
            caregiver_id=caregiver.id,
            caregiver_display_name=caregiver.display_name,
            service_region=shift.service_region,
            urgency=shift.urgency,
            shift_start_at=shift.start_at,
            shift_end_at=shift.end_at,
            agency_timezone=agency_tz,
            attempt_number=attempt_number,
            expires_at=expires_at,
        )
        draft_output = agent.draft_simulated_offer(draft_input)

        offer_status = "sent_simulated" if payload.auto_send else "drafted"
        offer = Offer(
            agency_id=agency_id,
            workflow_id=workflow.id,
            shift_id=shift.id,
            caregiver_id=caregiver.id,
            recommendation_id=workflow.recommendation_id,
            attempt_number=attempt_number,
            status=offer_status,
            channel="simulator",
            message_draft=draft_output.message_draft,
            sent_at=now if payload.auto_send else None,
            expires_at=expires_at,
            metadata_json={
                "max_offer_attempts": payload.max_offer_attempts,
                "expires_in_minutes": payload.expires_in_minutes,
                "actor_id": actor_id,
                "simulator_mode": True,
                "remaining_candidates_after_dispatch": max(0, len(untried) - 1),
            },
        )
        try:
            offer = self._offers.add_offer(offer)
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError("Concurrent offer creation detected for this workflow") from exc

        task_node = f"communication_draft_attempt_{attempt_number}"
        task = WorkflowTask(
            agency_id=agency_id,
            workflow_id=workflow.id,
            node_name=task_node,
            agent_id=CommunicationAgent.CONTRACT.agent_id,
            status="completed",
            attempt_count=1,
            idempotency_key=f"{workflow.id}:{task_node}",
            input_ref=f"caregiver:{caregiver.id}",
            output_ref=f"offer:{offer.id}",
            result_json={
                "offer_id": str(offer.id),
                "attempt_number": attempt_number,
                "channel": "simulator",
                "status": offer_status,
            },
            started_at=now,
            completed_at=now,
        )
        self._workflows.add_task(task)
        self._workflows.add_agent_execution(
            AgentExecution(
                agency_id=agency_id,
                workflow_id=workflow.id,
                task_id=task.id,
                agent_name=CommunicationAgent.CONTRACT.agent_name,
                agent_version=CommunicationAgent.CONTRACT.version,
                model_provider=draft_output.model_provider,
                model_name=draft_output.model_name,
                prompt_version=draft_output.prompt_version,
                input_hash=draft_output.input_hash,
                output_json={
                    "offer_id": str(offer.id),
                    "caregiver_id": str(caregiver.id),
                    "channel": "simulator",
                    "status": offer_status,
                },
                status="completed",
                latency_ms=0.0,
                token_usage_json={},
            )
        )

        prev_wf_status = workflow.status
        next_wf_status = "offer_pending" if payload.auto_send else "offer_drafted"
        workflow.status = next_wf_status
        workflow.current_node = "communication_offer"
        workflow.version += 1
        self._workflows.record_event(
            agency_id=agency_id,
            workflow_id=workflow.id,
            event_type="OFFER_DISPATCHED_SIMULATED",
            from_state=prev_wf_status,
            to_state=next_wf_status,
            node_name="communication",
            summary=(
                f"Dispatched simulator offer attempt #{attempt_number} "
                f"to caregiver {caregiver.synthetic_code}"
            ),
            payload_json={
                "offer_id": str(offer.id),
                "caregiver_id": str(caregiver.id),
                "attempt_number": attempt_number,
                "channel": "simulator",
                "expires_at": expires_at.isoformat(),
            },
            correlation_id=correlation_id,
        )
        return offer

    def dispatch_offer(
        self,
        *,
        agency_id: UUID,
        workflow_id: UUID,
        payload: DispatchOfferRequest,
        actor_id: str,
        correlation_id: str | None = None,
    ) -> OfferRead:
        """Draft & dispatch one simulated offer to the top untried eligible candidate."""
        self._ensure_simulator_mode()

        workflow = self._workflows.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if workflow is None:
            raise NotFoundError("Workflow not found")

        if workflow.status == "clarification_pending":
            raise ConflictError(
                "Workflow is awaiting coordinator clarification resolution before dispatching "
                "another offer",
                details={
                    "code": "CLARIFICATION_REQUIRED",
                    "workflow_status": workflow.status,
                },
            )
        if workflow.status not in ELIGIBLE_WORKFLOW_STATUSES_FOR_OFFER:
            raise ConflictError(
                f"Workflow in status '{workflow.status}' cannot dispatch a new offer",
                details={"workflow_status": workflow.status},
            )
        existing_offers = self._offers.list_by_workflow(
            agency_id=agency_id, workflow_id=workflow.id
        )
        unresolved = [
            o
            for o in existing_offers
            if o.status in {"conditional", "unclear"}
            and not bool((o.metadata_json or {}).get("clarification_resolved"))
        ]
        if unresolved:
            raise ConflictError(
                "Existing conditional/unclear offer must be explicitly resolved by a coordinator",
                details={
                    "code": "CLARIFICATION_REQUIRED",
                    "offer_id": str(unresolved[-1].id),
                },
            )
        if self._offers.get_accepted_for_workflow(agency_id=agency_id, workflow_id=workflow.id):
            raise ConflictError("Workflow already has an accepted offer awaiting human approval")
        if self._offers.get_active_pending_for_workflow(
            agency_id=agency_id, workflow_id=workflow.id
        ):
            raise ConflictError("Workflow already has an active pending offer")

        offer = self._create_offer_in_current_tx(
            agency_id=agency_id,
            workflow=workflow,
            payload=payload,
            actor_id=actor_id,
            correlation_id=correlation_id,
        )
        self._session.commit()
        return OfferRead.model_validate(offer)

    def get_offer_detail(self, *, agency_id: UUID, offer_id: UUID) -> OfferDetailResponse:
        """Return one simulated offer with optional classified caregiver response."""
        offer = self._offers.get_by_id(agency_id=agency_id, offer_id=offer_id)
        if offer is None:
            raise NotFoundError("Offer not found")
        response = self._offers.get_response_by_offer_id(agency_id=agency_id, offer_id=offer_id)
        return OfferDetailResponse(
            offer=OfferRead.model_validate(offer),
            response=CaregiverResponseRead.model_validate(response) if response else None,
        )

    def list_workflow_offers(
        self, *, agency_id: UUID, workflow_id: UUID
    ) -> list[OfferDetailResponse]:
        """List all offers and attached simulated responses for an agency workflow."""
        workflow = self._workflows.get_by_id(agency_id=agency_id, workflow_id=workflow_id)
        if workflow is None:
            raise NotFoundError("Workflow not found")
        offers = self._offers.list_by_workflow(agency_id=agency_id, workflow_id=workflow_id)
        details: list[OfferDetailResponse] = []
        for offer in offers:
            resp = self._offers.get_response_by_offer_id(agency_id=agency_id, offer_id=offer.id)
            details.append(
                OfferDetailResponse(
                    offer=OfferRead.model_validate(offer),
                    response=CaregiverResponseRead.model_validate(resp) if resp else None,
                )
            )
        return details

    def simulate_caregiver_response(
        self,
        *,
        agency_id: UUID,
        offer_id: UUID,
        payload: SimulateCaregiverResponseRequest,
        actor_id: str,
        correlation_id: str | None = None,
    ) -> OfferSimulationOutcomeResponse:
        """Classify simulated caregiver reply cleanly without ever auto-confirming assignments."""
        self._ensure_simulator_mode()

        offer = self._offers.get_by_id_for_update(agency_id=agency_id, offer_id=offer_id)
        if offer is None:
            raise NotFoundError("Offer not found")
        if offer.status != "sent_simulated":
            raise ConflictError(
                f"Cannot simulate caregiver response when offer status is '{offer.status}'",
                details={"offer_status": offer.status},
            )
        existing_response = self._offers.get_response_by_offer_id(
            agency_id=agency_id,
            offer_id=offer.id,
        )
        if existing_response is not None:
            raise ConflictError(
                "A simulated caregiver response has already been recorded for this offer"
            )

        workflow = self._workflows.get_by_id(agency_id=agency_id, workflow_id=offer.workflow_id)
        if workflow is None:
            raise NotFoundError("Workflow linked to offer was not found")

        now = utc_now()
        # Reject expired offers before classifying.
        if offer.expires_at is not None and now >= offer.expires_at:
            expired = self._offers.transition_offer_atomic(
                agency_id=agency_id,
                offer_id=offer.id,
                expected_version=offer.version,
                to_status="expired",
                metadata_json={
                    **dict(offer.metadata_json or {}),
                    "expired_reason": "response_after_expiry",
                },
            )
            if expired is None:
                self._session.rollback()
                raise ConflictError("Concurrent state update detected on offer")
            prev_wf_status = workflow.status
            workflow.status = "response_received"
            workflow.version += 1
            self._workflows.record_event(
                agency_id=agency_id,
                workflow_id=workflow.id,
                event_type="OFFER_EXPIRED",
                from_state=prev_wf_status,
                to_state="response_received",
                node_name="communication",
                summary=f"Offer attempt #{offer.attempt_number} expired before simulated reply",
                payload_json={"offer_id": str(offer.id), "code": "OFFER_EXPIRED"},
                correlation_id=correlation_id,
            )
            self._session.commit()
            raise ConflictError(
                "Offer response window has expired",
                details={"code": "OFFER_EXPIRED", "offer_id": str(offer.id)},
            )

        shift = self._shifts.get_by_id(agency_id=agency_id, shift_id=offer.shift_id)
        shift_ref = shift.external_ref if shift is not None else str(offer.shift_id)

        agent = self._build_communication_agent()
        classification, meta = agent.classify_caregiver_response(
            ResponseClassificationInput(
                agency_id=agency_id,
                workflow_id=str(workflow.id),
                offer_id=offer.id,
                caregiver_id=offer.caregiver_id,
                shift_external_ref=shift_ref,
                raw_simulated_text=payload.raw_simulated_text,
                correlation_id=correlation_id,
                use_llm_classifier=payload.use_llm_classifier,
            )
        )

        # Map intent deterministically. CONDITIONAL / QUESTION / UNCLEAR are NEVER ACCEPT.
        if classification.intent == "ACCEPT":
            next_offer_status = "accepted"
        elif classification.intent == "REJECT":
            next_offer_status = "rejected"
        elif classification.intent == "CONDITIONAL":
            next_offer_status = "conditional"
        else:
            next_offer_status = "unclear"

        max_attempts = int(
            (offer.metadata_json or {}).get("max_offer_attempts", DEFAULT_MAX_OFFER_ATTEMPTS)
        )
        untried = self._untried_candidate_ids(
            agency_id=agency_id,
            workflow_id=workflow.id,
            recommendation_id=workflow.recommendation_id,
        )
        remaining_attempts = max(0, max_attempts - offer.attempt_number)

        next_action: OfferNextAction
        if next_offer_status == "accepted":
            next_wf_status = "approval_pending"
            next_action = "await_human_approval"
        elif next_offer_status == "rejected":
            if len(untried) == 0 or remaining_attempts == 0:
                next_wf_status = "all_offers_exhausted"
                next_action = "all_offers_exhausted"
            else:
                next_wf_status = "response_received"
                next_action = "eligible_for_next_offer"
        else:
            next_wf_status = "clarification_pending"
            next_action = "await_clarification_or_escalation"

        clarification_required = next_offer_status in {"conditional", "unclear"}
        updated_offer = self._offers.transition_offer_atomic(
            agency_id=agency_id,
            offer_id=offer.id,
            expected_version=offer.version,
            to_status=next_offer_status,
            response_at=now,
            metadata_json={
                **dict(offer.metadata_json or {}),
                "response_actor_id": actor_id,
                "classified_intent": classification.intent,
                "next_action": next_action,
                "clarification_required": clarification_required,
                "clarification_resolved": False if clarification_required else True,
            },
        )
        if updated_offer is None:
            self._session.rollback()
            raise ConflictError("Concurrent update detected while recording caregiver response")

        scrubbed_text = (
            classification.sanitized_text or sanitize_simulator_text(payload.raw_simulated_text)[0]
        )
        response_row = CaregiverResponse(
            agency_id=agency_id,
            offer_id=offer.id,
            caregiver_id=offer.caregiver_id,
            raw_simulated_text=scrubbed_text,
            intent=classification.intent,
            structured_payload={
                "conditions": classification.conditions,
                "questions": classification.questions,
                "rationale": classification.rationale,
                "redacted_categories": classification.redacted_categories,
                "privacy_redacted": bool(classification.redacted_categories),
                "retention_policy": "simulator_scrubbed_no_unnecessary_pii",
                "injection_detected": classification.injection_detected,
                "guardrail_overridden": classification.guardrail_overridden,
                "fallback_used": classification.fallback_used,
                "repair_attempted": classification.repair_attempted,
            },
            confidence=classification.confidence,
            model_provider=classification.model_provider,
            model_name=classification.model_name,
            prompt_version=classification.prompt_version,
            received_at=now,
        )
        try:
            response_row = self._offers.add_response(response_row)
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError("Duplicate response submission for this offer") from exc

        task_node = f"communication_classify_attempt_{offer.attempt_number}"
        task = WorkflowTask(
            agency_id=agency_id,
            workflow_id=workflow.id,
            node_name=task_node,
            agent_id=CommunicationAgent.CONTRACT.agent_id,
            status="completed",
            attempt_count=1,
            idempotency_key=f"{workflow.id}:{task_node}",
            input_ref=f"offer:{offer.id}",
            output_ref=f"response:{response_row.id}",
            result_json={
                "offer_id": str(offer.id),
                "intent": classification.intent,
                "offer_status": next_offer_status,
                "next_action": next_action,
            },
            started_at=now,
            completed_at=now,
        )
        self._workflows.add_task(task)
        self._workflows.add_agent_execution(
            AgentExecution(
                agency_id=agency_id,
                workflow_id=workflow.id,
                task_id=task.id,
                agent_name=meta.agent_name,
                agent_version=meta.agent_version,
                model_provider=meta.model_provider,
                model_name=meta.model_name,
                prompt_version=meta.prompt_version,
                input_hash=meta.input_hash,
                output_json=meta.output_payload,
                status=meta.status,
                latency_ms=meta.latency_ms,
                token_usage_json=meta.token_usage,
                error_code=meta.error_code,
            )
        )

        prev_wf_status = workflow.status
        workflow.status = next_wf_status
        workflow.current_node = (
            "approval_gate" if next_offer_status == "accepted" else "communication"
        )
        workflow.version += 1
        self._workflows.record_event(
            agency_id=agency_id,
            workflow_id=workflow.id,
            event_type="CAREGIVER_RESPONSE_CLASSIFIED",
            from_state=prev_wf_status,
            to_state=next_wf_status,
            node_name="communication",
            summary=(
                f"Classified simulated response for attempt #{offer.attempt_number} "
                f"as {classification.intent} -> {next_wf_status}"
            ),
            payload_json={
                "offer_id": str(offer.id),
                "response_id": str(response_row.id),
                "intent": classification.intent,
                "confidence": classification.confidence,
                "next_action": next_action,
                "auto_assignment_created": False,
            },
            correlation_id=correlation_id,
        )
        self._session.commit()

        return OfferSimulationOutcomeResponse(
            offer=OfferRead.model_validate(updated_offer),
            response=CaregiverResponseRead.model_validate(response_row),
            workflow_status=workflow.status,
            next_action=next_action,
            remaining_candidate_count=len(untried),
            remaining_offer_attempts=remaining_attempts,
            auto_assignment_created=False,
        )

    def expire_offer(
        self,
        *,
        agency_id: UUID,
        offer_id: UUID,
        payload: ExpireOfferRequest,
        actor_id: str,
        correlation_id: str | None = None,
    ) -> OfferExpirationOutcomeResponse:
        """Expire a pending simulated offer and optionally advance to the next candidate."""
        self._ensure_simulator_mode()

        offer = self._offers.get_by_id_for_update(agency_id=agency_id, offer_id=offer_id)
        if offer is None:
            raise NotFoundError("Offer not found")
        if offer.status not in ACTIVE_PENDING_OFFER_STATUSES:
            raise ConflictError(
                f"Only drafted or sent_simulated offers can be expired (status='{offer.status}')"
            )

        workflow = self._workflows.get_by_id(agency_id=agency_id, workflow_id=offer.workflow_id)
        if workflow is None:
            raise NotFoundError("Workflow linked to offer was not found")

        scrubbed_reason, _ = sanitize_simulator_text(payload.reason)
        expired_offer = self._offers.transition_offer_atomic(
            agency_id=agency_id,
            offer_id=offer.id,
            expected_version=offer.version,
            to_status="expired",
            metadata_json={
                **dict(offer.metadata_json or {}),
                "expired_by": actor_id,
                "expired_reason": scrubbed_reason,
            },
        )
        if expired_offer is None:
            self._session.rollback()
            raise ConflictError("Concurrent update detected while expiring offer")

        max_attempts = int(
            (offer.metadata_json or {}).get("max_offer_attempts", DEFAULT_MAX_OFFER_ATTEMPTS)
        )
        expires_in_minutes = int((offer.metadata_json or {}).get("expires_in_minutes", 30))
        untried = self._untried_candidate_ids(
            agency_id=agency_id,
            workflow_id=workflow.id,
            recommendation_id=workflow.recommendation_id,
        )
        remaining_attempts = max(0, max_attempts - offer.attempt_number)
        exhausted = len(untried) == 0 or remaining_attempts == 0

        prev_wf_status = workflow.status
        next_wf_status = "all_offers_exhausted" if exhausted else "response_received"
        workflow.status = next_wf_status
        workflow.current_node = "communication"
        workflow.version += 1
        self._workflows.record_event(
            agency_id=agency_id,
            workflow_id=workflow.id,
            event_type="OFFER_EXPIRED",
            from_state=prev_wf_status,
            to_state=next_wf_status,
            node_name="communication",
            summary=f"Simulated offer attempt #{offer.attempt_number} expired: {scrubbed_reason}",
            payload_json={
                "offer_id": str(offer.id),
                "reason": scrubbed_reason,
                "remaining_candidates": len(untried),
                "remaining_offer_attempts": remaining_attempts,
            },
            correlation_id=correlation_id,
        )

        next_offer_read: OfferRead | None = None
        if payload.auto_advance_next_candidate and not exhausted:
            next_offer = self._create_offer_in_current_tx(
                agency_id=agency_id,
                workflow=workflow,
                payload=DispatchOfferRequest(
                    expires_in_minutes=expires_in_minutes,
                    max_offer_attempts=max_attempts,
                    auto_send=True,
                ),
                actor_id=actor_id,
                correlation_id=correlation_id,
            )
            next_offer_read = OfferRead.model_validate(next_offer)
            untried = self._untried_candidate_ids(
                agency_id=agency_id,
                workflow_id=workflow.id,
                recommendation_id=workflow.recommendation_id,
            )
            remaining_attempts = max(0, max_attempts - next_offer.attempt_number)

        self._session.commit()
        return OfferExpirationOutcomeResponse(
            expired_offer=OfferRead.model_validate(cast(Any, expired_offer)),
            next_offer=next_offer_read,
            workflow_status=workflow.status,
            remaining_candidate_count=len(untried),
            remaining_offer_attempts=remaining_attempts,
            auto_assignment_created=False,
        )

    def resolve_clarification(
        self,
        *,
        agency_id: UUID,
        offer_id: UUID,
        payload: ClarificationResolutionRequest,
        actor_id: str,
        correlation_id: str | None = None,
    ) -> OfferClarificationOutcomeResponse:
        """Explicitly resolve a CONDITIONAL, QUESTION, or UNCLEAR offer by a coordinator."""
        self._ensure_simulator_mode()

        offer = self._offers.get_by_id_for_update(agency_id=agency_id, offer_id=offer_id)
        if offer is None:
            raise NotFoundError("Offer not found")
        if offer.status not in {"conditional", "unclear"}:
            raise ConflictError(
                f"Only conditional or unclear offers can resolve clarification "
                f"(status='{offer.status}')",
                details={"offer_status": offer.status},
            )
        if bool((offer.metadata_json or {}).get("clarification_resolved")):
            raise ConflictError("Clarification for this offer has already been resolved")

        workflow = self._workflows.get_by_id(agency_id=agency_id, workflow_id=offer.workflow_id)
        if workflow is None:
            raise NotFoundError("Workflow linked to offer was not found")
        if workflow.status != "clarification_pending":
            raise ConflictError(
                f"Workflow is in status '{workflow.status}', expected 'clarification_pending'",
                details={"workflow_status": workflow.status},
            )

        max_attempts = int(
            (offer.metadata_json or {}).get("max_offer_attempts", DEFAULT_MAX_OFFER_ATTEMPTS)
        )
        untried = self._untried_candidate_ids(
            agency_id=agency_id,
            workflow_id=workflow.id,
            recommendation_id=workflow.recommendation_id,
        )
        remaining_attempts = max(0, max_attempts - offer.attempt_number)
        exhausted = len(untried) == 0 or remaining_attempts == 0
        scrubbed_note, _ = sanitize_simulator_text(payload.coordinator_note)

        next_action: ClarificationNextAction
        if payload.decision == "move_to_next_candidate":
            next_offer_status = offer.status
            next_wf_status = "all_offers_exhausted" if exhausted else "response_received"
            next_action = "all_offers_exhausted" if exhausted else "eligible_for_next_offer"
        elif payload.decision == "confirm_unconditional_accept":
            if self._offers.get_accepted_for_workflow(agency_id=agency_id, workflow_id=workflow.id):
                raise ConflictError(
                    "Workflow already has an accepted offer awaiting human approval"
                )
            next_offer_status = "accepted"
            next_wf_status = "approval_pending"
            next_action = "await_human_approval"
        else:
            next_offer_status = offer.status
            next_wf_status = "escalated"
            next_action = "escalated"

        try:
            updated_offer = self._offers.transition_offer_atomic(
                agency_id=agency_id,
                offer_id=offer.id,
                expected_version=offer.version,
                to_status=next_offer_status,
                metadata_json={
                    **dict(offer.metadata_json or {}),
                    "clarification_required": False,
                    "clarification_resolved": True,
                    "clarification_decision": payload.decision,
                    "clarification_resolved_by": actor_id,
                    "clarification_resolved_at": utc_now().isoformat(),
                    "clarification_note": scrubbed_note,
                    "next_action": next_action,
                },
            )
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError("Conflicting offer resolution detected") from exc

        if updated_offer is None:
            self._session.rollback()
            raise ConflictError("Concurrent update detected while resolving clarification")

        prev_wf_status = workflow.status
        workflow.status = next_wf_status
        workflow.current_node = (
            "approval_gate" if next_wf_status == "approval_pending" else "communication"
        )
        workflow.version += 1
        self._workflows.record_event(
            agency_id=agency_id,
            workflow_id=workflow.id,
            event_type="OFFER_CLARIFICATION_RESOLVED",
            from_state=prev_wf_status,
            to_state=next_wf_status,
            node_name="communication",
            summary=(
                f"Coordinator resolved clarification for attempt #{offer.attempt_number}: "
                f"{payload.decision} -> {next_wf_status}"
            ),
            payload_json={
                "offer_id": str(offer.id),
                "decision": payload.decision,
                "next_action": next_action,
                "resolved_by": actor_id,
                "auto_assignment_created": False,
            },
            correlation_id=correlation_id,
        )
        self._session.commit()
        return OfferClarificationOutcomeResponse(
            offer=OfferRead.model_validate(updated_offer),
            workflow_status=workflow.status,
            decision=payload.decision,
            next_action=next_action,
            remaining_candidate_count=len(untried),
            remaining_offer_attempts=remaining_attempts,
            auto_assignment_created=False,
        )
