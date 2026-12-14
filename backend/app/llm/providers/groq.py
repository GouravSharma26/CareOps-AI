"""Groq provider adapter using the official `groq` Python SDK."""

import json
import time
from typing import Any

import groq
import httpx
from pydantic import ValidationError

from app.infrastructure.config import ProviderName
from app.llm.base import LLMProvider
from app.llm.errors import LLMError, LLMErrorCode
from app.llm.schemas import LLMRequest, LLMResponse, ToolCall, ToolDefinition, UsageMetadata


def _normalize_schema_node(node: Any) -> Any:
    """Recursively normalize JSON schema types (e.g. Gemini uppercase types -> JSON Schema)."""
    if isinstance(node, list):
        return [_normalize_schema_node(item) for item in node]
    if not isinstance(node, dict):
        return node
    normalized: dict[str, Any] = {}
    for key, val in node.items():
        if key == "type" and isinstance(val, str):
            normalized[key] = val.lower()
        else:
            normalized[key] = _normalize_schema_node(val)
    return normalized


def _translate_tool_definition(tool: ToolDefinition) -> dict[str, Any]:
    """Translate provider-neutral ToolDefinition into Groq OpenAI-compatible tool schema."""
    params = _normalize_schema_node(dict(tool.parameters_json_schema))
    if "type" not in params:
        params["type"] = "object"
    if params.get("type") == "object" and "properties" not in params:
        params["properties"] = {}
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": params,
        },
    }


def _extract_retry_after(exc: groq.APIStatusError) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers and hasattr(headers, "get"):
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            try:
                return float(raw)
            except ValueError:
                return None
    return None


def _map_groq_error(exc: Exception) -> LLMError:
    if isinstance(exc, groq.AuthenticationError | groq.PermissionDeniedError):
        return LLMError(
            code=LLMErrorCode.AUTHENTICATION_ERROR,
            message="Groq authentication failed or API key is unauthorized",
            provider="groq",
            retryable=False,
            fallback_eligible=False,
            status_code=getattr(exc, "status_code", 401),
            error_category="authentication_error",
        )
    if isinstance(exc, groq.RateLimitError):
        msg_lower = str(exc).lower()
        if any(marker in msg_lower for marker in ("daily", "tpd", "rpd", "quota", "billing")):
            return LLMError(
                code=LLMErrorCode.QUOTA_EXHAUSTED,
                message=f"Groq free-tier or account quota exhausted: {exc}",
                provider="groq",
                retryable=False,
                fallback_eligible=False,
                status_code=getattr(exc, "status_code", 429),
                error_category="quota_exhausted",
            )
        return LLMError(
            code=LLMErrorCode.RATE_LIMITED,
            message=f"Groq rate limit exceeded: {exc}",
            provider="groq",
            retryable=True,
            fallback_eligible=True,
            status_code=getattr(exc, "status_code", 429),
            retry_after_seconds=_extract_retry_after(exc),
            error_category="rate_limited",
        )
    if isinstance(exc, groq.APITimeoutError | TimeoutError | httpx.TimeoutException):
        return LLMError(
            code=LLMErrorCode.TIMEOUT,
            message=f"Groq request timed out: {exc}",
            provider="groq",
            retryable=True,
            fallback_eligible=True,
            error_category="timeout",
        )
    if isinstance(exc, groq.BadRequestError | groq.UnprocessableEntityError):
        return LLMError(
            code=LLMErrorCode.INVALID_REQUEST,
            message=f"Groq rejected request: {exc}",
            provider="groq",
            retryable=False,
            fallback_eligible=False,
            status_code=getattr(exc, "status_code", 400),
            error_category="invalid_request",
        )
    if isinstance(exc, groq.APIConnectionError | ConnectionError | OSError):
        return LLMError(
            code=LLMErrorCode.SERVICE_UNAVAILABLE,
            message=f"Groq temporary connection error: {type(exc).__name__}",
            provider="groq",
            retryable=True,
            fallback_eligible=True,
            error_category="connection_error",
        )
    if isinstance(exc, groq.APIStatusError):
        status_code = getattr(exc, "status_code", None)
        return LLMError(
            code=LLMErrorCode.SERVICE_UNAVAILABLE,
            message=f"Groq service error ({status_code}): {exc}",
            provider="groq",
            retryable=True,
            fallback_eligible=True,
            status_code=status_code,
            error_category="service_unavailable",
        )
    return LLMError(
        code=LLMErrorCode.SERVICE_UNAVAILABLE,
        message=f"Unexpected Groq error: {type(exc).__name__}",
        provider="groq",
        retryable=True,
        fallback_eligible=True,
        error_category="service_unavailable",
    )


class GroqProvider(LLMProvider):
    """Groq adapter backed by `groq.Groq` chat completions with SDK retries disabled."""

    name: ProviderName = "groq"
    default_model: str
    supports_structured_output: bool = True
    supports_function_calling: bool = True

    def __init__(
        self,
        *,
        api_key: str | None,
        default_model: str = "openai/gpt-oss-20b",
        default_timeout_seconds: float = 25.0,
        default_max_output_tokens: int = 1024,
        simulator_mode: bool = True,
        free_tier_verified: bool = False,
        verified_free_models: list[str] | None = None,
        client: Any = None,
    ) -> None:
        self.default_model = default_model
        self._default_timeout_seconds = default_timeout_seconds
        self._default_max_output_tokens = default_max_output_tokens
        self._simulator_mode = simulator_mode
        self._free_tier_verified = free_tier_verified
        self._verified_free_models = set(verified_free_models or ["openai/gpt-oss-20b"])
        self._free_allowance_exhausted = False
        if client is not None:
            self._client: Any = client
        else:
            if not api_key or not api_key.strip():
                raise LLMError(
                    code=LLMErrorCode.CONFIGURATION_ERROR,
                    message="GROQ_API_KEY is missing",
                    provider="groq",
                    retryable=False,
                    fallback_eligible=False,
                )
            self._client = groq.Groq(
                api_key=api_key.strip(),
                timeout=default_timeout_seconds,
                max_retries=0,
            )

    def is_free_tier_available(self, model: str | None = None) -> bool:
        """Return True only if free allowance is verified, not exhausted, and model is allowed."""
        target_model = model or self.default_model
        if self._free_allowance_exhausted:
            return False
        return self._free_tier_verified and target_model in self._verified_free_models

    def mark_free_allowance_exhausted(self) -> None:
        """Record that runtime quota exhaustion was observed for free-tier calls."""
        self._free_allowance_exhausted = True

    def generate(self, request: LLMRequest) -> LLMResponse:
        """Invoke Groq `chat.completions.create` with bounded settings and validation."""
        model_name = request.model or self.default_model
        timeout_seconds = request.timeout_seconds or self._default_timeout_seconds
        max_output_tokens = request.max_output_tokens or self._default_max_output_tokens

        messages: list[dict[str, str]] = []
        if request.system_instruction:
            messages.append({"role": "system", "content": request.system_instruction})
        messages.append({"role": "user", "content": request.prompt})

        kwargs: dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "temperature": request.temperature,
            "max_completion_tokens": max_output_tokens,
            "timeout": timeout_seconds,
        }

        if request.response_schema is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.response_schema.__name__,
                    "strict": False,
                    "schema": request.response_schema.model_json_schema(),
                },
            }

        if request.tools:
            kwargs["tools"] = [_translate_tool_definition(tool) for tool in request.tools]

        started = time.perf_counter()
        try:
            completion = self._client.chat.completions.create(**kwargs)
        except Exception as exc:
            mapped = _map_groq_error(exc)
            if mapped.code == LLMErrorCode.QUOTA_EXHAUSTED:
                self._free_allowance_exhausted = True
            raise mapped from exc

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return self._normalize_response(
            completion=completion,
            request=request,
            model_name=model_name,
            elapsed_ms=elapsed_ms,
        )

    def _normalize_response(
        self,
        *,
        completion: Any,
        request: LLMRequest,
        model_name: str,
        elapsed_ms: float,
    ) -> LLMResponse:
        choices = getattr(completion, "choices", None) or []
        if not choices:
            raise LLMError(
                code=LLMErrorCode.MALFORMED_OUTPUT,
                message="Groq returned no completion choices",
                provider="groq",
                retryable=False,
                fallback_eligible=True,
                error_category="malformed_output",
            )

        choice = choices[0]
        message = getattr(choice, "message", None)
        content: str | None = getattr(message, "content", None)
        parsed_dict: dict[str, Any] | None = None

        if request.response_schema is not None:
            if not content:
                raise LLMError(
                    code=LLMErrorCode.MALFORMED_OUTPUT,
                    message="Groq returned empty structured output",
                    provider="groq",
                    retryable=False,
                    fallback_eligible=True,
                    error_category="malformed_output",
                )
            try:
                validated = request.response_schema.model_validate_json(content)
                parsed_dict = validated.model_dump(mode="json")
            except (ValidationError, ValueError) as exc:
                raise LLMError(
                    code=LLMErrorCode.MALFORMED_OUTPUT,
                    message=f"Groq returned invalid structured output: {type(exc).__name__}",
                    provider="groq",
                    retryable=False,
                    fallback_eligible=True,
                    error_category="malformed_output",
                ) from exc

        tool_calls: list[ToolCall] = []
        raw_tool_calls = getattr(message, "tool_calls", None) or []
        for tc in raw_tool_calls:
            fn = getattr(tc, "function", None)
            fn_name = getattr(fn, "name", None)
            raw_args = getattr(fn, "arguments", "{}")
            if not isinstance(fn_name, str):
                raise LLMError(
                    code=LLMErrorCode.MALFORMED_OUTPUT,
                    message="Groq returned malformed tool call without function name",
                    provider="groq",
                    retryable=False,
                    fallback_eligible=True,
                    error_category="malformed_output",
                )
            try:
                args_dict = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                raise LLMError(
                    code=LLMErrorCode.MALFORMED_OUTPUT,
                    message="Groq returned invalid JSON tool arguments",
                    provider="groq",
                    retryable=False,
                    fallback_eligible=True,
                    error_category="malformed_output",
                ) from exc
            tool_calls.append(
                ToolCall(
                    id=getattr(tc, "id", None),
                    name=fn_name,
                    arguments=args_dict,
                )
            )

        usage_meta = getattr(completion, "usage", None)
        input_tokens = int(getattr(usage_meta, "prompt_tokens", 0) or 0)
        output_tokens = int(getattr(usage_meta, "completion_tokens", 0) or 0)
        total_tokens = int(getattr(usage_meta, "total_tokens", 0) or (input_tokens + output_tokens))

        return LLMResponse(
            provider="groq",
            model=getattr(completion, "model", None) or model_name,
            model_version=getattr(completion, "id", None),
            text=content,
            parsed=parsed_dict,
            tool_calls=tool_calls,
            usage=UsageMetadata(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
                latency_ms=elapsed_ms,
                estimated_cost_usd=0.0,
                free_tier_assumed=self.is_free_tier_available(model_name),
            ),
            finish_reason=getattr(choice, "finish_reason", None),
            request_id=request.request_id,
            simulator_mode=self._simulator_mode,
        )
