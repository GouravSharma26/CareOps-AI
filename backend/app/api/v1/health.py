"""Health, readiness, and service version endpoints."""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.infrastructure.config import Settings, get_settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Liveness/readiness response schema."""

    status: Literal["ok", "degraded"]
    environment: str
    simulator_mode: bool
    timestamp: datetime


class VersionResponse(BaseModel):
    """Service metadata response schema."""

    name: str
    version: str
    environment: str
    llm_provider: str
    simulator_mode: bool


@router.get("/health/live", response_model=HealthResponse)
def health_live(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Return process liveness status."""
    return HealthResponse(
        status="ok",
        environment=settings.app_env,
        simulator_mode=settings.simulator_mode,
        timestamp=datetime.now(UTC),
    )


@router.get("/health/ready", response_model=HealthResponse)
def health_ready(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Return readiness status (dependency checks will expand in Milestone 1/2)."""
    return HealthResponse(
        status="ok",
        environment=settings.app_env,
        simulator_mode=settings.simulator_mode,
        timestamp=datetime.now(UTC),
    )


@router.get("/version", response_model=VersionResponse)
def get_version(settings: Settings = Depends(get_settings)) -> VersionResponse:
    """Return safe application version and mode metadata."""
    return VersionResponse(
        name=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        llm_provider=settings.llm_provider,
        simulator_mode=settings.simulator_mode,
    )
