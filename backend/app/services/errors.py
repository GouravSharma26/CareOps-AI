"""Structured application error hierarchy mapped to stable HTTP responses."""

from typing import Any


class AppError(Exception):
    """Base application error producing a stable API JSON error envelope."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


class BadRequestError(AppError):
    """HTTP 400 error for invalid business/header inputs."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(status_code=400, code="VALIDATION_ERROR", message=message, details=details)


class UnauthorizedError(AppError):
    """HTTP 401 error for missing, expired, invalid, or revoked credentials."""

    def __init__(self, message: str = "Authentication required") -> None:
        super().__init__(status_code=401, code="UNAUTHORIZED", message=message)


class ForbiddenError(AppError):
    """HTTP 403 error for insufficient role or cross-tenant permission denial."""

    def __init__(self, message: str = "Permission denied") -> None:
        super().__init__(status_code=403, code="FORBIDDEN", message=message)


class NotFoundError(AppError):
    """HTTP 404 error when resource does not exist in authorized agency scope."""

    def __init__(self, message: str = "Resource not found") -> None:
        super().__init__(status_code=404, code="NOT_FOUND", message=message)


class ConflictError(AppError):
    """HTTP 409 error for state, uniqueness, overlap, or optimistic version conflicts."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(status_code=409, code="CONFLICT", message=message, details=details)


class IdempotencyConflictError(AppError):
    """HTTP 409 error when an Idempotency-Key is reused with a different payload."""

    def __init__(self, message: str = "Idempotency key reused with conflicting payload") -> None:
        super().__init__(status_code=409, code="IDEMPOTENCY_CONFLICT", message=message)


class RateLimitedError(AppError):
    """HTTP 429 error when login or API rate limits are exceeded."""

    def __init__(self, message: str = "Too many requests; please try again shortly") -> None:
        super().__init__(status_code=429, code="RATE_LIMITED", message=message)
