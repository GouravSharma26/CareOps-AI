"""Deterministic fake LLM provider for offline CI, tests, and simulator fallback."""

import json
import time
from collections import deque
from enum import Enum
from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel

from app.infrastructure.config import ProviderName
from app.llm.base import LLMProvider
from app.llm.errors import LLMError, LLMErrorCode
from app.llm.schemas import LLMRequest, LLMResponse, ToolCall, UsageMetadata


def _build_default_for_annotation(annotation: Any, field_name: str) -> Any:
    """Build a deterministic placeholder value matching a Pydantic field type."""
    origin = get_origin(annotation)
    if origin is Literal:
        args = get_args(annotation)
        return args[0] if args else "sample"
    if origin in (Union, UnionType):
        non_none = [arg for arg in get_args(annotation) if arg is not type(None)]
        if non_none:
            return _build_default_for_annotation(non_none[0], field_name)
        return None
    if origin is list:
        args = get_args(annotation)
        item_val = _build_default_for_annotation(args[0], field_name) if args else "item"
        return [item_val]
    if origin is dict:
        return {}
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        members = list(annotation)
        return members[0].value if members else "enum_value"
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _build_default_model_dict(annotation)
    if annotation is bool:
        return True
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    return f"fake_{field_name}"


def _build_default_model_dict(schema_cls: type[BaseModel]) -> dict[str, Any]:
    """Generate a deterministic valid dictionary for any simple Pydantic BaseModel."""
    data: dict[str, Any] = {}
    for name, field_info in schema_cls.model_fields.items():
        if not field_info.is_required() and field_info.default is not None:
            default_val = field_info.default
            data[name] = default_val.value if isinstance(default_val, Enum) else default_val
        else:
            data[name] = _build_default_for_annotation(field_info.annotation, name)
    return data


class FakeLLMProvider(LLMProvider):
    """Offline deterministic LLM provider that never requires credentials or network."""

    name: ProviderName = "fake"
    default_model: str = "fake-deterministic-v1"
    supports_structured_output: bool = True
    supports_function_calling: bool = True

    def __init__(
        self,
        *,
        default_model: str = "fake-deterministic-v1",
        scripted_responses: list[LLMResponse | Exception] | None = None,
    ) -> None:
        self.default_model = default_model
        self._scripted: deque[LLMResponse | Exception] = deque(scripted_responses or [])

    def generate(self, request: LLMRequest) -> LLMResponse:
        """Return a deterministic scripted or synthesized response."""
        started = time.perf_counter()
        if self._scripted:
            next_item = self._scripted.popleft()
            if isinstance(next_item, Exception):
                raise next_item
            return next_item

        model_name = request.model or self.default_model
        parsed: dict[str, Any] | None = None
        text: str | None = None
        tool_calls: list[ToolCall] = []

        if request.response_schema is not None:
            candidate_dict = _build_default_model_dict(request.response_schema)
            validated = request.response_schema.model_validate(candidate_dict)
            parsed = validated.model_dump(mode="json")
            text = json.dumps(parsed)
        elif request.tools:
            first_tool = request.tools[0]
            props = first_tool.parameters_json_schema.get("properties", {})
            args = {k: f"fake_{k}" for k in props}
            tool_calls = [
                ToolCall(
                    id=f"fake_call_{request.request_id[:8]}",
                    name=first_tool.name,
                    arguments=args,
                )
            ]
        else:
            text = (
                f"[SIMULATOR:{model_name}] Deterministic response "
                f"for prompt ({len(request.prompt)} chars)."
            )

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        input_tokens = max(1, len(request.prompt.split()))
        output_tokens = max(1, len((text or "").split())) if text else 8
        return LLMResponse(
            provider="fake",
            model=model_name,
            model_version="fake-1",
            text=text,
            parsed=parsed,
            tool_calls=tool_calls,
            usage=UsageMetadata(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=input_tokens + output_tokens,
                latency_ms=elapsed_ms,
                estimated_cost_usd=0.0,
                free_tier_assumed=True,
            ),
            finish_reason="tool_calls" if tool_calls else "stop",
            request_id=request.request_id,
            simulator_mode=True,
        )

    def raise_scripted_error(self, code: LLMErrorCode, message: str) -> None:
        """Helper to queue a synthetic failure for tests."""
        self._scripted.append(
            LLMError(
                code=code,
                message=message,
                provider="fake",
                retryable=code in {LLMErrorCode.RATE_LIMITED, LLMErrorCode.TIMEOUT},
                fallback_eligible=code in {LLMErrorCode.RATE_LIMITED, LLMErrorCode.TIMEOUT},
            )
        )
