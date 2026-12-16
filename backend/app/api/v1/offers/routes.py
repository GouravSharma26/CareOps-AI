"""Agency-scoped API routes for Milestone 5 simulated offers and caregiver replies."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.infrastructure.config import Settings, get_settings
from app.observability.logging import correlation_id_ctx
from app.schemas.offer import (
    ClarificationResolutionRequest,
    ExpireOfferRequest,
    OfferClarificationOutcomeResponse,
    OfferDetailResponse,
    OfferExpirationOutcomeResponse,
    OfferSimulationOutcomeResponse,
    SimulateCaregiverResponseRequest,
)
from app.services.auth_service import AuthenticatedPrincipal
from app.services.offer_service import OfferService

router = APIRouter(prefix="/offers", tags=["offers"])


@router.get("/{offer_id}", response_model=OfferDetailResponse)
def get_offer(
    offer_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OfferDetailResponse:
    """Return one simulated offer and its classified caregiver response within agency scope."""
    return OfferService(db, settings=settings).get_offer_detail(
        agency_id=principal.agency_id,
        offer_id=offer_id,
    )


@router.post("/{offer_id}/simulate-response", response_model=OfferSimulationOutcomeResponse)
def simulate_caregiver_response(
    offer_id: UUID,
    payload: SimulateCaregiverResponseRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OfferSimulationOutcomeResponse:
    """Submit a simulated caregiver reply for classification without auto-confirming."""
    return OfferService(db, settings=settings).simulate_caregiver_response(
        agency_id=principal.agency_id,
        offer_id=offer_id,
        payload=payload,
        actor_id=f"user:{principal.user_id}",
        correlation_id=correlation_id_ctx.get(),
    )


@router.post("/{offer_id}/expire", response_model=OfferExpirationOutcomeResponse)
def expire_offer(
    offer_id: UUID,
    payload: ExpireOfferRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OfferExpirationOutcomeResponse:
    """Mark a pending simulated offer expired and optionally advance to the next candidate."""
    return OfferService(db, settings=settings).expire_offer(
        agency_id=principal.agency_id,
        offer_id=offer_id,
        payload=payload or ExpireOfferRequest(),
        actor_id=f"user:{principal.user_id}",
        correlation_id=correlation_id_ctx.get(),
    )


@router.post("/{offer_id}/resolve-clarification", response_model=OfferClarificationOutcomeResponse)
def resolve_offer_clarification(
    offer_id: UUID,
    payload: ClarificationResolutionRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OfferClarificationOutcomeResponse:
    """Resolve a CONDITIONAL, QUESTION, or UNCLEAR reply explicitly by a coordinator."""
    return OfferService(db, settings=settings).resolve_clarification(
        agency_id=principal.agency_id,
        offer_id=offer_id,
        payload=payload,
        actor_id=f"user:{principal.user_id}",
        correlation_id=correlation_id_ctx.get(),
    )
