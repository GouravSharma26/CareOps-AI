"""Typed error taxonomy for LLM providers and gateway routing."""

from enum import StrEnum

from app.infrastructure.config import ProviderName
from app.observability.logging import redact_sensitive_text


class LLMErrorCode(StrEnum):
    """Classified LLM failure categories."""

    AUTHENTICATION_ERROR = "AUTHENTICATION_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    TIMEOUT = "TIMEOUT"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    INVALID_REQUEST = "INVALID_REQUEST"
    MALFORMED_OUTPUT = "MALFORMED_OUTPUT"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
    FALLBACK_UNAVAILABLE = "FALLBACK_UNAVAILABLE"
    ALL_PROVIDERS_FAILED = "ALL_PROVIDERS_FAILED"


class LLMError(Exception):
    """Structured exception raised by LLM adapters and gateway."""

    def __init__(
        self,
        *,
        code: LLMErrorCode,
        message: str,
        provider: ProviderName | str,
        retryable: bool = False,
        fallback_eligible: bool = False,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
        error_category: str | None = None,
        coordinator_notification_required: bool = False,
        workflow_resumable: bool = False,
    ) -> None:
        safe_message = redact_sensitive_text(message)
        super().__init__(safe_message)
        self.code = code
        self.message = safe_message
        self.provider = provider
        self.retryable = retryable
        self.fallback_eligible = fallback_eligible
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.error_category = error_category or code.value.lower()
        self.coordinator_notification_required = coordinator_notification_required
        self.workflow_resumable = workflow_resumable

    def __str__(self) -> str:
        return f"[{self.provider}:{self.code.value}] {self.message}"
