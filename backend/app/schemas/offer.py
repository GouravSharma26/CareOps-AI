"""Pydantic v2 schemas for Milestone 5 simulated offers and caregiver responses."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMBaseModel

OfferStatus = Literal[
    "drafted",
    "sent_simulated",
    "accepted",
    "rejected",
    "conditional",
    "unclear",
    "expired",
    "cancelled",
]

CaregiverResponseIntent = Literal[
    "ACCEPT",
    "REJECT",
    "CONDITIONAL",
    "QUESTION",
    "UNCLEAR",
]

OfferNextAction = Literal[
    "await_human_approval",
    "eligible_for_next_offer",
    "await_clarification_or_escalation",
    "all_offers_exhausted",
]

ClarificationDecision = Literal[
    "move_to_next_candidate",
    "confirm_unconditional_accept",
    "escalate",
]

ClarificationNextAction = Literal[
    "eligible_for_next_offer",
    "await_human_approval",
    "all_offers_exhausted",
    "escalated",
]


class DispatchOfferRequest(BaseModel):
    """Request to draft and dispatch a simulated offer to a ranked eligible candidate."""

    caregiver_id: UUID | None = None
    expires_in_minutes: int = Field(default=30, ge=1, le=240)
    max_offer_attempts: int = Field(default=3, ge=1, le=10)
    auto_send: bool = True


class SimulateCaregiverResponseRequest(BaseModel):
    """Request submitting simulated caregiver reply text for a pending offer."""

    raw_simulated_text: str = Field(min_length=1, max_length=2000)
    use_llm_classifier: bool = True


class ExpireOfferRequest(BaseModel):
    """Request marking an active pending offer as expired."""

    reason: str = Field(default="response_window_elapsed", min_length=2, max_length=200)
    auto_advance_next_candidate: bool = False


class ClarificationResolutionRequest(BaseModel):
    """Coordinator decision resolving a CONDITIONAL, QUESTION, or UNCLEAR reply."""

    decision: ClarificationDecision
    coordinator_note: str = Field(min_length=3, max_length=500)


class CaregiverResponseRead(ORMBaseModel):
    """Serialized classified simulated caregiver reply."""

    id: UUID
    agency_id: UUID
    offer_id: UUID
    caregiver_id: UUID
    raw_simulated_text: str
    intent: str
    structured_payload: dict[str, Any]
    confidence: float
    model_provider: str
    model_name: str
    prompt_version: str
    received_at: datetime
    created_at: datetime


class OfferRead(ORMBaseModel):
    """Serialized simulated shift-recovery offer."""

    id: UUID
    agency_id: UUID
    workflow_id: UUID
    shift_id: UUID
    caregiver_id: UUID
    recommendation_id: UUID | None
    attempt_number: int
    status: str
    channel: str
    message_draft: str
    sent_at: datetime | None
    expires_at: datetime | None
    response_at: datetime | None
    metadata_json: dict[str, Any]
    version: int
    created_at: datetime
    updated_at: datetime


class OfferDetailResponse(BaseModel):
    """Full offer record with optional simulated caregiver response."""

    offer: OfferRead
    response: CaregiverResponseRead | None = None


class OfferSimulationOutcomeResponse(BaseModel):
    """Result after classifying a simulated caregiver response."""

    offer: OfferRead
    response: CaregiverResponseRead
    workflow_status: str
    next_action: OfferNextAction
    remaining_candidate_count: int
    remaining_offer_attempts: int
    auto_assignment_created: bool = False


class OfferExpirationOutcomeResponse(BaseModel):
    """Result after expiring a pending simulated offer."""

    expired_offer: OfferRead
    next_offer: OfferRead | None = None
    workflow_status: str
    remaining_candidate_count: int
    remaining_offer_attempts: int
    auto_assignment_created: bool = False


class OfferClarificationOutcomeResponse(BaseModel):
    """Result after a coordinator explicitly resolves a clarification-pending offer."""

    offer: OfferRead
    workflow_status: str
    decision: ClarificationDecision
    next_action: ClarificationNextAction
    remaining_candidate_count: int
    remaining_offer_attempts: int
    auto_assignment_created: bool = False
