"""Controlled LLM gateway handling retries, fallback routing, budgets, and metrics."""

import logging
import random
import time
from collections.abc import Callable

from opentelemetry import trace

from app.infrastructure.config import ProviderName, Settings
from app.llm.base import LLMProvider
from app.llm.budgets import WorkflowBudgetTracker
from app.llm.errors import LLMError, LLMErrorCode
from app.llm.registry import ProviderRegistry
from app.llm.schemas import LLMRequest, LLMResponse
from app.llm.usage import (
    AttemptFinalStatus,
    InMemoryUsageStore,
    LLMMetricsSnapshot,
    UsageRecord,
    UsageStore,
)

tracer = trace.get_tracer("careops.llm")
logger = logging.getLogger("app.llm.gateway")


class LLMGateway:
    """Single entry point for all model calls with bounded retries, failover, and telemetry."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: ProviderRegistry | None = None,
        budget_tracker: WorkflowBudgetTracker | None = None,
        usage_store: UsageStore | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._settings = settings
        self._registry = registry or ProviderRegistry.from_settings(settings)
        self._budget_tracker = budget_tracker or WorkflowBudgetTracker(
            max_calls_per_workflow=settings.llm_max_calls_per_workflow,
        )
        self._usage_store: UsageStore = usage_store or InMemoryUsageStore()
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._jitter = jitter_fn

    @property
    def usage_store(self) -> UsageStore:
        """Expose recorded metadata-only usage store."""
        return self._usage_store

    @property
    def budget_tracker(self) -> WorkflowBudgetTracker:
        """Expose workflow budget tracker."""
        return self._budget_tracker

    def get_metrics(self, workflow_id: str | None = None) -> LLMMetricsSnapshot:
        """Return aggregated LLM retry, failover, latency, and provider usage metrics."""
        return self._usage_store.compute_metrics(workflow_id=workflow_id)

    def generate(
        self,
        request: LLMRequest,
        *,
        provider_override: ProviderName | None = None,
    ) -> LLMResponse:
        """Execute an LLM request with bounded retries, deadline checks, and safe failover."""
        self._budget_tracker.check_and_reserve_call(request.workflow_id)
        bounded_request = self._apply_request_caps(request)
        primary_name: ProviderName = provider_override or self._settings.llm_provider
        deadline_seconds = (
            request.workflow_deadline_seconds or self._settings.llm_workflow_deadline_seconds
        )
        deadline = self._monotonic() + deadline_seconds

        with tracer.start_as_current_span("llm.gateway.generate") as span:
            span.set_attribute("llm.primary_provider", primary_name)
            span.set_attribute("llm.request_id", bounded_request.request_id)
            span.set_attribute("llm.prompt_version", bounded_request.prompt_version)
            span.set_attribute("llm.schema_version", bounded_request.schema_version)
            if bounded_request.workflow_id:
                span.set_attribute("workflow.id", bounded_request.workflow_id)

            try:
                response = self._execute_with_retries(
                    provider_name=primary_name,
                    request=bounded_request,
                    fallback_used=False,
                    deadline=deadline,
                )
                self._budget_tracker.record_output_tokens(
                    bounded_request.workflow_id,
                    response.usage.output_tokens,
                )
                return response
            except LLMError as primary_err:
                fallback_name = self._settings.llm_fallback_provider
                if (
                    provider_override is not None
                    or not self._settings.llm_fallback_enabled
                    or fallback_name is None
                    or fallback_name == primary_name
                    or not primary_err.fallback_eligible
                ):
                    raise

                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    raise LLMError(
                        code=LLMErrorCode.TIMEOUT,
                        message="Workflow deadline exhausted before fallback provider could run",
                        provider="gateway",
                        retryable=False,
                        fallback_eligible=False,
                        error_category="workflow_deadline_exceeded",
                    ) from primary_err

                fallback_provider = self._registry.get(fallback_name)
                fallback_model = self._resolve_model_for(fallback_name, fallback_provider)
                self._enforce_free_tier_for_fallback(
                    fallback_name=fallback_name,
                    fallback_provider=fallback_provider,
                    fallback_model=fallback_model,
                    request=bounded_request,
                )

                fallback_request = bounded_request.model_copy(update={"model": fallback_model})
                try:
                    response = self._execute_with_retries(
                        provider_name=fallback_name,
                        request=fallback_request,
                        fallback_used=True,
                        deadline=deadline,
                    )
                    self._budget_tracker.record_output_tokens(
                        bounded_request.workflow_id,
                        response.usage.output_tokens,
                    )
                    return response
                except LLMError as fallback_err:
                    raise LLMError(
                        code=LLMErrorCode.ALL_PROVIDERS_FAILED,
                        message=(
                            f"Primary provider '{primary_name}' failed ({primary_err.code.value}) "
                            f"and fallback '{fallback_name}' failed ({fallback_err.code.value})"
                        ),
                        provider="gateway",
                        retryable=False,
                        fallback_eligible=False,
                        status_code=fallback_err.status_code or primary_err.status_code,
                        error_category="all_providers_failed",
                    ) from fallback_err

    def _resolve_model_for(self, provider_name: ProviderName, provider: LLMProvider) -> str:
        if provider_name == "groq":
            return self._settings.groq_model
        if provider_name == "gemini":
            return self._settings.resolved_gemini_model
        return provider.default_model

    def _enforce_free_tier_for_fallback(
        self,
        *,
        fallback_name: ProviderName,
        fallback_provider: LLMProvider,
        fallback_model: str,
        request: LLMRequest,
    ) -> None:
        if self._settings.llm_allow_paid_usage or fallback_name == "fake":
            return

        allowed = False
        if fallback_name == "groq":
            provider_allows = True
            checker = getattr(fallback_provider, "is_free_tier_available", None)
            if callable(checker):
                provider_allows = bool(checker(fallback_model))
            allowed = (
                self._settings.groq_free_tier_verified
                and fallback_model in self._settings.groq_verified_free_model_list
                and provider_allows
            )

        if not allowed:
            self._record_usage(
                request=request,
                provider_name=fallback_name,
                model_name=fallback_model,
                model_version=None,
                attempt_number=1,
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                latency_ms=0.0,
                success=False,
                error_code=LLMErrorCode.FALLBACK_UNAVAILABLE.value,
                error_category="free_tier_unverified_or_exhausted",
                status_code=None,
                fallback_used=True,
                final_status="fallback_unavailable",
            )
            logger.warning(
                "llm_fallback_unavailable",
                extra={
                    "extra_fields": {
                        "event_name": "llm_fallback_unavailable",
                        "workflow_id": request.workflow_id,
                        "agent_id": request.agent_id,
                        "provider": fallback_name,
                        "model": fallback_model,
                        "coordinator_notification_required": True,
                        "workflow_resumable": True,
                    }
                },
            )
            raise LLMError(
                code=LLMErrorCode.FALLBACK_UNAVAILABLE,
                message=(
                    f"Fallback to '{fallback_name}' ({fallback_model}) blocked: "
                    "free allowance unverified or exhausted while LLM_ALLOW_PAID_USAGE=false"
                ),
                provider=fallback_name,
                retryable=False,
                fallback_eligible=False,
                error_category="free_tier_unverified_or_exhausted",
                coordinator_notification_required=True,
                workflow_resumable=True,
            )

    def _apply_request_caps(self, request: LLMRequest) -> LLMRequest:
        max_tokens = min(
            request.max_output_tokens or self._settings.llm_max_output_tokens,
            self._settings.llm_max_output_tokens,
        )
        timeout = min(
            request.timeout_seconds or float(self._settings.llm_timeout_seconds),
            float(self._settings.llm_timeout_seconds),
        )
        return request.model_copy(
            update={
                "max_output_tokens": max_tokens,
                "timeout_seconds": timeout,
            }
        )

    def _execute_with_retries(
        self,
        *,
        provider_name: ProviderName,
        request: LLMRequest,
        fallback_used: bool,
        deadline: float,
    ) -> LLMResponse:
        provider: LLMProvider = self._registry.get(provider_name)
        max_retries = self._settings.max_retries_for(provider_name)
        last_error: LLMError | None = None

        for attempt_idx in range(max_retries + 1):
            attempt_number = attempt_idx + 1
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                raise LLMError(
                    code=LLMErrorCode.TIMEOUT,
                    message=(
                        f"Workflow deadline exhausted before {provider_name} "
                        f"attempt {attempt_number}"
                    ),
                    provider=provider_name,
                    retryable=False,
                    fallback_eligible=not fallback_used,
                    error_category="workflow_deadline_exceeded",
                )

            capped_timeout = min(
                request.timeout_seconds or float(self._settings.llm_timeout_seconds),
                remaining,
            )
            attempt_request = request.model_copy(update={"timeout_seconds": capped_timeout})

            started = time.perf_counter()
            try:
                response = provider.generate(attempt_request)
                if fallback_used and not response.fallback_used:
                    response = response.model_copy(update={"fallback_used": True})
                final_status: AttemptFinalStatus = (
                    "fallback_succeeded" if fallback_used else "succeeded"
                )
                self._record_usage(
                    request=attempt_request,
                    provider_name=provider_name,
                    model_name=response.model,
                    model_version=response.model_version,
                    attempt_number=attempt_number,
                    input_tokens=response.usage.input_tokens,
                    output_tokens=response.usage.output_tokens,
                    total_tokens=response.usage.total_tokens,
                    latency_ms=response.usage.latency_ms,
                    success=True,
                    error_code=None,
                    error_category=None,
                    status_code=None,
                    fallback_used=fallback_used,
                    final_status=final_status,
                )
                return response
            except LLMError as exc:
                last_error = exc
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                will_retry = exc.retryable and attempt_idx < max_retries

                if will_retry:
                    delay = self._compute_backoff(
                        provider_name=provider_name,
                        retry_index=attempt_idx,
                        retry_after=exc.retry_after_seconds,
                    )
                    remaining_after_err = deadline - self._monotonic()
                    if remaining_after_err <= 0 or delay >= remaining_after_err:
                        will_retry = False

                fail_status: AttemptFinalStatus = (
                    "retrying" if will_retry else ("fallback_failed" if fallback_used else "failed")
                )
                self._record_usage(
                    request=attempt_request,
                    provider_name=provider_name,
                    model_name=attempt_request.model or provider.default_model,
                    model_version=None,
                    attempt_number=attempt_number,
                    input_tokens=0,
                    output_tokens=0,
                    total_tokens=0,
                    latency_ms=elapsed_ms,
                    success=False,
                    error_code=exc.code.value,
                    error_category=exc.error_category,
                    status_code=exc.status_code,
                    fallback_used=fallback_used,
                    final_status=fail_status,
                )
                if not will_retry:
                    raise
                self._sleep(delay)

        if last_error is not None:
            raise last_error
        raise LLMError(
            code=LLMErrorCode.SERVICE_UNAVAILABLE,
            message="Provider execution failed without captured error",
            provider=provider_name,
        )

    def _compute_backoff(
        self,
        *,
        provider_name: ProviderName,
        retry_index: int,
        retry_after: float | None,
    ) -> float:
        base = self._settings.gemini_busy_backoff_base_seconds if provider_name == "gemini" else 0.5
        exp_delay = float(base * (2**retry_index))
        jitter = float(self._jitter(0.0, 0.25 * base)) if base > 0 else 0.0
        computed = exp_delay + jitter
        if retry_after is not None and retry_after > 0:
            return float(max(computed, retry_after))
        return computed

    def _record_usage(
        self,
        *,
        request: LLMRequest,
        provider_name: ProviderName,
        model_name: str,
        model_version: str | None,
        attempt_number: int,
        input_tokens: int,
        output_tokens: int,
        total_tokens: int,
        latency_ms: float,
        success: bool,
        error_code: str | None,
        error_category: str | None,
        status_code: int | None,
        fallback_used: bool,
        final_status: AttemptFinalStatus,
    ) -> None:
        self._usage_store.record(
            UsageRecord(
                request_id=request.request_id,
                correlation_id=request.correlation_id,
                workflow_id=request.workflow_id,
                task_id=request.task_id,
                agent_id=request.agent_id,
                provider=provider_name,
                model=model_name,
                model_version=model_version,
                attempt_number=attempt_number,
                prompt_version=request.prompt_version,
                schema_version=request.schema_version,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
                latency_ms=latency_ms,
                success=success,
                error_code=error_code,
                error_category=error_category,
                status_code=status_code,
                fallback_used=fallback_used,
                final_status=final_status,
            )
        )
