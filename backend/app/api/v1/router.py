"""Root API v1 router wiring all domain and auth modules."""

from fastapi import APIRouter

from app.api.v1.agencies.routes import router as agencies_router
from app.api.v1.agents.routes import router as agents_router
from app.api.v1.auth.routes import router as auth_router
from app.api.v1.auth.routes import users_router
from app.api.v1.availability.routes import router as availability_router
from app.api.v1.caregivers.routes import router as caregivers_router
from app.api.v1.clients.routes import router as clients_router
from app.api.v1.credentials.routes import router as credentials_router
from app.api.v1.events.routes import router as events_router
from app.api.v1.health import router as health_router
from app.api.v1.offers.routes import router as offers_router
from app.api.v1.scheduling.routes import router as scheduling_router
from app.api.v1.shifts.routes import router as shifts_router
from app.api.v1.skills.routes import router as skills_router
from app.api.v1.workflows.routes import router as workflows_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(agencies_router)
api_router.include_router(clients_router)
api_router.include_router(caregivers_router)
api_router.include_router(skills_router)
api_router.include_router(credentials_router)
api_router.include_router(availability_router)
api_router.include_router(shifts_router)
api_router.include_router(scheduling_router)
api_router.include_router(workflows_router)
api_router.include_router(offers_router)
api_router.include_router(agents_router)
api_router.include_router(events_router)
