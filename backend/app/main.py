"""FastAPI application entrypoint and middleware wiring."""

from collections.abc import Awaitable, Callable
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.infrastructure.config import Settings, get_settings
from app.observability.logging import (
    configure_logging,
    correlation_id_ctx,
    request_id_ctx,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the CareOps AI FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging(service_name="careops-api", environment=resolved_settings.app_env)

    application = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url="/api/v1/redoc",
    )
    application.state.settings = resolved_settings
    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: resolved_settings

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def bind_request_context(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        correlation_id = request.headers.get("X-Correlation-ID") or request_id
        req_token = request_id_ctx.set(request_id)
        corr_token = correlation_id_ctx.set(correlation_id)
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(req_token)
            correlation_id_ctx.reset(corr_token)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Correlation-ID"] = correlation_id
        return response

    application.include_router(api_router, prefix="/api/v1")
    return application


app = create_app()
