"""Typed request, response, tool, and usage schemas for the LLM gateway."""

from typing import Any, TypeVar
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.infrastructure.config import ProviderName

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class ToolDefinition(BaseModel):
    """Typed tool declaration exposed to an LLM call."""

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=512)
    parameters_json_schema: dict[str, Any]


class ToolCall(BaseModel):
    """Structured tool-call proposal emitted by a model (never auto-executed)."""

    id: str | None = None
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class UsageMetadata(BaseModel):
    """Token and latency telemetry for a single provider invocation."""

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    free_tier_assumed: bool = True


class LLMRequest(BaseModel):
    """Bounded, traceable request sent through the LLM gateway."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    prompt: str = Field(min_length=1)
    system_instruction: str | None = None
    model: str | None = None
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=32768)
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=300.0)
    workflow_deadline_seconds: float | None = Field(default=None, gt=0.0, le=600.0)
    response_schema: type[BaseModel] | None = None
    tools: list[ToolDefinition] = Field(default_factory=list)

    workflow_id: str | None = None
    task_id: str | None = None
    agent_id: str | None = None
    correlation_id: str | None = None
    request_id: str = Field(default_factory=lambda: str(uuid4()))
    prompt_version: str = "v1"
    schema_version: str = "v1"


class LLMResponse(BaseModel):
    """Normalized provider response returned by the LLM gateway."""

    provider: ProviderName
    model: str
    model_version: str | None = None
    text: str | None = None
    parsed: dict[str, Any] | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    usage: UsageMetadata
    finish_reason: str | None = None
    request_id: str
    fallback_used: bool = False
    simulator_mode: bool = True

    def parse_as(self, schema_cls: type[SchemaT]) -> SchemaT:
        """Validate `parsed` dictionary into the caller's Pydantic model."""
        if self.parsed is None:
            raise ValueError("Response does not contain structured parsed output")
        return schema_cls.model_validate(self.parsed)
