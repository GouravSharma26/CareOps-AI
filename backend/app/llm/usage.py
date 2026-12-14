"""Safe LLM usage tracking and metrics aggregation without prompt bodies or secrets."""

import logging
from datetime import UTC, datetime
from threading import Lock
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from app.infrastructure.config import ProviderName

logger = logging.getLogger("app.llm.usage")

AttemptFinalStatus = Literal[
    "succeeded",
    "retrying",
    "failed",
    "fallback_succeeded",
    "fallback_failed",
    "fallback_unavailable",
]


class UsageRecord(BaseModel):
    """Metadata-only usage record for a single provider attempt."""

    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    request_id: str
    correlation_id: str | None = None
    workflow_id: str | None = None
    task_id: str | None = None
    agent_id: str | None = None
    provider: ProviderName | str
    model: str
    model_version: str | None = None
    attempt_number: int = Field(default=1, ge=1)
    prompt_version: str = "v1"
    schema_version: str = "v1"
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    success: bool
    error_code: str | None = None
    error_category: str | None = None
    status_code: int | None = None
    fallback_used: bool = False
    final_status: AttemptFinalStatus = "succeeded"


class ProviderUsageStats(BaseModel):
    """Aggregated safe usage counters per provider."""

    attempts: int = 0
    successes: int = 0
    failures: int = 0
    total_tokens: int = 0
    total_latency_ms: float = 0.0


class LLMMetricsSnapshot(BaseModel):
    """Operational and research metrics derived from recorded LLM attempts."""

    gemini_attempts: int = 0
    gemini_success_rate: float = 0.0
    gemini_retry_count: int = 0
    gemini_503_504_count: int = 0
    gemini_quota_exhaustion_count: int = 0
    groq_fallback_count: int = 0
    groq_fallback_success_rate: float = 0.0
    groq_fallback_unavailable_count: int = 0
    total_llm_latency_ms: float = 0.0
    provider_usage: dict[str, ProviderUsageStats] = Field(default_factory=dict)


class UsageStore(Protocol):
    """Interface for recording safe LLM usage telemetry."""

    def record(self, item: UsageRecord) -> None:
        """Persist or emit a usage record."""
        ...

    def list_records(self, workflow_id: str | None = None) -> list[UsageRecord]:
        """Retrieve recorded usage items, optionally filtered by workflow ID."""
        ...

    def compute_metrics(self, workflow_id: str | None = None) -> LLMMetricsSnapshot:
        """Compute operational LLM retry and failover metrics."""
        ...


class InMemoryUsageStore:
    """Thread-safe in-memory usage store with structured logging and metrics."""

    def __init__(self, max_items: int = 2000) -> None:
        self._max_items = max_items
        self._records: list[UsageRecord] = []
        self._lock = Lock()

    def record(self, item: UsageRecord) -> None:
        """Store usage metadata and emit a structured log entry without prompt content."""
        with self._lock:
            self._records.append(item)
            if len(self._records) > self._max_items:
                self._records.pop(0)
        logger.info(
            "llm_usage_recorded",
            extra={
                "extra_fields": {
                    "event_name": "llm_usage",
                    "request_id": item.request_id,
                    "correlation_id": item.correlation_id,
                    "workflow_id": item.workflow_id,
                    "task_id": item.task_id,
                    "agent_id": item.agent_id,
                    "provider": item.provider,
                    "model": item.model,
                    "model_version": item.model_version,
                    "attempt_number": item.attempt_number,
                    "input_tokens": item.input_tokens,
                    "output_tokens": item.output_tokens,
                    "total_tokens": item.total_tokens,
                    "latency_ms": round(item.latency_ms, 2),
                    "success": item.success,
                    "error_code": item.error_code,
                    "error_category": item.error_category,
                    "status_code": item.status_code,
                    "fallback_used": item.fallback_used,
                    "final_status": item.final_status,
                }
            },
        )

    def list_records(self, workflow_id: str | None = None) -> list[UsageRecord]:
        """Return stored usage records, optionally filtered by `workflow_id`."""
        with self._lock:
            if workflow_id is None:
                return list(self._records)
            return [item for item in self._records if item.workflow_id == workflow_id]

    def compute_metrics(self, workflow_id: str | None = None) -> LLMMetricsSnapshot:
        """Aggregate retry, failure, fallback, latency, and per-provider metrics."""
        records = self.list_records(workflow_id=workflow_id)
        provider_stats: dict[str, ProviderUsageStats] = {}

        gemini_attempts = 0
        gemini_successes = 0
        gemini_retry_count = 0
        gemini_503_504_count = 0
        gemini_quota_exhaustion_count = 0
        groq_fallback_calls = 0
        groq_fallback_successes = 0
        groq_fallback_unavailable_count = 0
        total_latency = 0.0

        for rec in records:
            prov_key = str(rec.provider)
            stats = provider_stats.setdefault(prov_key, ProviderUsageStats())
            if rec.final_status != "fallback_unavailable":
                stats.attempts += 1
                stats.total_tokens += rec.total_tokens
                stats.total_latency_ms += rec.latency_ms
                total_latency += rec.latency_ms
                if rec.success:
                    stats.successes += 1
                else:
                    stats.failures += 1

            if prov_key == "gemini":
                gemini_attempts += 1
                if rec.success:
                    gemini_successes += 1
                if rec.attempt_number > 1:
                    gemini_retry_count += 1
                if rec.status_code in {503, 504} or rec.error_category in {
                    "service_unavailable",
                    "timeout",
                }:
                    if rec.status_code in {503, 504}:
                        gemini_503_504_count += 1
                if rec.error_code == "QUOTA_EXHAUSTED":
                    gemini_quota_exhaustion_count += 1

            if prov_key == "groq" and rec.fallback_used:
                if rec.final_status == "fallback_unavailable":
                    groq_fallback_unavailable_count += 1
                else:
                    groq_fallback_calls += 1
                    if rec.success:
                        groq_fallback_successes += 1

        return LLMMetricsSnapshot(
            gemini_attempts=gemini_attempts,
            gemini_success_rate=(
                round(gemini_successes / gemini_attempts, 4) if gemini_attempts else 0.0
            ),
            gemini_retry_count=gemini_retry_count,
            gemini_503_504_count=gemini_503_504_count,
            gemini_quota_exhaustion_count=gemini_quota_exhaustion_count,
            groq_fallback_count=groq_fallback_calls,
            groq_fallback_success_rate=(
                round(groq_fallback_successes / groq_fallback_calls, 4)
                if groq_fallback_calls
                else 0.0
            ),
            groq_fallback_unavailable_count=groq_fallback_unavailable_count,
            total_llm_latency_ms=round(total_latency, 2),
            provider_usage=provider_stats,
        )
