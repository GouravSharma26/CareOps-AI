"""Google Gemini provider adapter using the official `google-genai` SDK."""

import json
import time
from typing import Any, Protocol

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from app.infrastructure.config import ProviderName
from app.llm.base import LLMProvider
from app.llm.errors import LLMError, LLMErrorCode
from app.llm.schemas import LLMRequest, LLMResponse, ToolCall, UsageMetadata


class _GeminiModelsProtocol(Protocol):
    def generate_content(
        self,
        *,
        model: str,
        contents: Any,
        config: Any = None,
    ) -> Any: ...

    def list(self) -> Any: ...


class _GeminiClientProtocol(Protocol):
    @property
    def models(self) -> _GeminiModelsProtocol: ...


_QUOTA_EXHAUSTION_MARKERS = (
    "per day",
    "per_day",
    "daily",
    "rpd",
    "limit: 0",
    "billing",
    "insufficient_quota",
    "account quota",
    "free_tier_requests, limit: 0",
)

_TRANSIENT_RATE_LIMIT_MARKERS = (
    "per minute",
    "per_minute",
    "rpm",
    "tpm",
    "retry in",
    "try again in",
    "rate limit",
)


def _parse_retry_after(error: genai_errors.APIError) -> float | None:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    if headers and hasattr(headers, "get"):
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            try:
                return float(raw)
            except ValueError:
                return None
    return None


def _classify_gemini_429(error: genai_errors.APIError, retry_after: float | None) -> LLMError:
    details = getattr(error, "details", None)
    combined = f"{error} {details or ''}".lower()

    if any(marker in combined for marker in _QUOTA_EXHAUSTION_MARKERS):
        return LLMError(
            code=LLMErrorCode.QUOTA_EXHAUSTED,
            message=f"Gemini quota exhausted: {error}",
            provider="gemini",
            retryable=False,
            fallback_eligible=True,
            status_code=429,
            error_category="quota_exhausted",
        )

    if retry_after is not None or any(
        marker in combined for marker in _TRANSIENT_RATE_LIMIT_MARKERS
    ):
        return LLMError(
            code=LLMErrorCode.RATE_LIMITED,
            message=f"Gemini temporary rate limit exceeded: {error}",
            provider="gemini",
            retryable=True,
            fallback_eligible=True,
            status_code=429,
            retry_after_seconds=retry_after,
            error_category="rate_limited",
        )

    # Ambiguous 429 without transient/Retry-After signals: fail over instead of futile retries.
    return LLMError(
        code=LLMErrorCode.QUOTA_EXHAUSTED,
        message=f"Gemini quota or rate capacity exhausted (429): {error}",
        provider="gemini",
        retryable=False,
        fallback_eligible=True,
        status_code=429,
        error_category="quota_exhausted",
    )


def _map_gemini_api_error(error: genai_errors.APIError) -> LLMError:
    status_code: int | None = getattr(error, "code", None)
    message = str(error)
    retry_after = _parse_retry_after(error)

    if status_code in {401, 403}:
        return LLMError(
            code=LLMErrorCode.AUTHENTICATION_ERROR,
            message="Gemini authentication failed or API key is unauthorized",
            provider="gemini",
            retryable=False,
            fallback_eligible=False,
            status_code=status_code,
            error_category="authentication_error",
        )
    if status_code == 429:
        return _classify_gemini_429(error, retry_after)
    if status_code in {408, 504}:
        return LLMError(
            code=LLMErrorCode.TIMEOUT,
            message=f"Gemini request timed out ({status_code}): {message}",
            provider="gemini",
            retryable=True,
            fallback_eligible=True,
            status_code=status_code,
            error_category="timeout",
        )
    if status_code in {400, 404, 422}:
        return LLMError(
            code=LLMErrorCode.INVALID_REQUEST,
            message=f"Gemini rejected request ({status_code}): {message}",
            provider="gemini",
            retryable=False,
            fallback_eligible=False,
            status_code=status_code,
            error_category="invalid_request",
        )
    return LLMError(
        code=LLMErrorCode.SERVICE_UNAVAILABLE,
        message=f"Gemini service unavailable ({status_code}): {message}",
        provider="gemini",
        retryable=True,
        fallback_eligible=True,
        status_code=status_code,
        error_category="service_unavailable",
    )


class GeminiProvider(LLMProvider):
    """Google Gemini adapter backed by `google.genai.Client`."""

    name: ProviderName = "gemini"
    default_model: str
    supports_structured_output: bool = True
    supports_function_calling: bool = True

    def __init__(
        self,
        *,
        api_key: str | None,
        default_model: str = "gemini-3.5-flash-lite",
        default_timeout_seconds: float = 25.0,
        default_max_output_tokens: int = 1024,
        simulator_mode: bool = True,
        client: _GeminiClientProtocol | None = None,
    ) -> None:
        self.default_model = default_model
        self._default_timeout_seconds = default_timeout_seconds
        self._default_max_output_tokens = default_max_output_tokens
        self._simulator_mode = simulator_mode
        if client is not None:
            self._client: _GeminiClientProtocol = client
        else:
            if not api_key or not api_key.strip():
                raise LLMError(
                    code=LLMErrorCode.CONFIGURATION_ERROR,
                    message="GEMINI_API_KEY is missing",
                    provider="gemini",
                    retryable=False,
                    fallback_eligible=False,
                )
            self._client = genai.Client(api_key=api_key.strip())

    def generate(self, request: LLMRequest) -> LLMResponse:
        """Invoke Gemini `models.generate_content` with SDK retries disabled."""
        model_name = request.model or self.default_model
        timeout_seconds = request.timeout_seconds or self._default_timeout_seconds
        max_output_tokens = request.max_output_tokens or self._default_max_output_tokens

        config_kwargs: dict[str, Any] = {
            "temperature": request.temperature,
            "max_output_tokens": max_output_tokens,
            "http_options": genai_types.HttpOptions(
                timeout=max(1, int(timeout_seconds * 1000)),
                retry_options=genai_types.HttpRetryOptions(attempts=1),
            ),
        }
        if request.system_instruction:
            config_kwargs["system_instruction"] = request.system_instruction

        if request.response_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = request.response_schema

        if request.tools:
            declarations = [
                genai_types.FunctionDeclaration(
                    name=tool.name,
                    description=tool.description,
                    parameters_json_schema=tool.parameters_json_schema,
                )
                for tool in request.tools
            ]
            config_kwargs["tools"] = [genai_types.Tool(function_declarations=declarations)]
            config_kwargs["automatic_function_calling"] = (
                genai_types.AutomaticFunctionCallingConfig(disable=True)
            )

        config = genai_types.GenerateContentConfig(**config_kwargs)
        started = time.perf_counter()

        try:
            raw_response = self._client.models.generate_content(
                model=model_name,
                contents=request.prompt,
                config=config,
            )
        except genai_errors.APIError as exc:
            raise _map_gemini_api_error(exc) from exc
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise LLMError(
                code=LLMErrorCode.TIMEOUT,
                message=f"Gemini request timed out after {timeout_seconds}s",
                provider="gemini",
                retryable=True,
                fallback_eligible=True,
                error_category="timeout",
            ) from exc
        except (httpx.ConnectError, httpx.RemoteProtocolError, ConnectionError, OSError) as exc:
            raise LLMError(
                code=LLMErrorCode.SERVICE_UNAVAILABLE,
                message=f"Gemini temporary connection error: {type(exc).__name__}",
                provider="gemini",
                retryable=True,
                fallback_eligible=True,
                error_category="connection_error",
            ) from exc
        except Exception as exc:
            raise LLMError(
                code=LLMErrorCode.SERVICE_UNAVAILABLE,
                message=f"Unexpected Gemini client error: {type(exc).__name__}",
                provider="gemini",
                retryable=True,
                fallback_eligible=True,
                error_category="service_unavailable",
            ) from exc

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return self._normalize_response(
            raw_response=raw_response,
            request=request,
            model_name=model_name,
            elapsed_ms=elapsed_ms,
        )

    def _normalize_response(
        self,
        *,
        raw_response: Any,
        request: LLMRequest,
        model_name: str,
        elapsed_ms: float,
    ) -> LLMResponse:
        text_val: str | None = getattr(raw_response, "text", None)
        parsed_dict: dict[str, Any] | None = None

        if request.response_schema is not None:
            raw_parsed = getattr(raw_response, "parsed", None)
            try:
                if raw_parsed is not None:
                    validated = request.response_schema.model_validate(raw_parsed)
                elif text_val:
                    validated = request.response_schema.model_validate_json(text_val)
                else:
                    raise ValueError("Empty structured response from Gemini")
                parsed_dict = validated.model_dump(mode="json")
                if text_val is None:
                    text_val = json.dumps(parsed_dict)
            except (ValidationError, ValueError, TypeError) as exc:
                raise LLMError(
                    code=LLMErrorCode.MALFORMED_OUTPUT,
                    message=f"Gemini returned invalid structured output: {type(exc).__name__}",
                    provider="gemini",
                    retryable=False,
                    fallback_eligible=True,
                    error_category="malformed_output",
                ) from exc

        tool_calls: list[ToolCall] = []
        raw_calls = getattr(raw_response, "function_calls", None) or []
        for idx, fc in enumerate(raw_calls):
            fc_name = getattr(fc, "name", None)
            fc_args = getattr(fc, "args", None) or {}
            if not isinstance(fc_name, str) or not isinstance(fc_args, dict):
                raise LLMError(
                    code=LLMErrorCode.MALFORMED_OUTPUT,
                    message="Gemini returned malformed function call payload",
                    provider="gemini",
                    retryable=False,
                    fallback_eligible=True,
                    error_category="malformed_output",
                )
            tool_calls.append(
                ToolCall(
                    id=getattr(fc, "id", None) or f"gemini_call_{idx}",
                    name=fc_name,
                    arguments=dict(fc_args),
                )
            )

        usage_meta = getattr(raw_response, "usage_metadata", None)
        input_tokens = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
        total_tokens = int(
            getattr(usage_meta, "total_token_count", 0) or (input_tokens + output_tokens)
        )

        candidates = getattr(raw_response, "candidates", None) or []
        finish_reason: str | None = None
        if candidates:
            raw_finish = getattr(candidates[0], "finish_reason", None)
            finish_reason = str(raw_finish) if raw_finish is not None else None

        return LLMResponse(
            provider="gemini",
            model=model_name,
            model_version=getattr(raw_response, "model_version", None),
            text=text_val,
            parsed=parsed_dict,
            tool_calls=tool_calls,
            usage=UsageMetadata(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
                latency_ms=elapsed_ms,
                estimated_cost_usd=0.0,
                free_tier_assumed=True,
            ),
            finish_reason=finish_reason,
            request_id=request.request_id,
            simulator_mode=self._simulator_mode,
        )
