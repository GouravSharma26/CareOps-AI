"""Unit tests for Fake, Gemini, and Groq LLM provider adapters using mocked SDK clients."""

from types import SimpleNamespace
from typing import Any

import groq
import httpx
import pytest
from google.genai import errors as genai_errors
from pydantic import BaseModel

from app.llm.errors import LLMError, LLMErrorCode
from app.llm.providers.fake import FakeLLMProvider
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.groq import GroqProvider
from app.llm.schemas import LLMRequest, ToolDefinition


class CandidateSummary(BaseModel):
    status: str
    eligible: bool
    score: int


def test_fake_provider_text_structured_and_tool_calls() -> None:
    provider = FakeLLMProvider()

    text_resp = provider.generate(LLMRequest(prompt="Summarize shift"))
    assert text_resp.provider == "fake"
    assert text_resp.simulator_mode is True
    assert text_resp.text and "SIMULATOR" in text_resp.text

    struct_resp = provider.generate(
        LLMRequest(prompt="Classify candidate", response_schema=CandidateSummary)
    )
    validated = struct_resp.parse_as(CandidateSummary)
    assert isinstance(validated.status, str)
    assert isinstance(validated.eligible, bool)

    tool_resp = provider.generate(
        LLMRequest(
            prompt="Check availability",
            tools=[
                ToolDefinition(
                    name="get_availability",
                    description="Fetch availability",
                    parameters_json_schema={
                        "type": "object",
                        "properties": {"caregiver_id": {"type": "string"}},
                    },
                )
            ],
        )
    )
    assert len(tool_resp.tool_calls) == 1
    assert tool_resp.tool_calls[0].name == "get_availability"


def test_gemini_provider_missing_key_raises_configuration_error() -> None:
    with pytest.raises(LLMError) as exc_info:
        GeminiProvider(api_key=None)
    assert exc_info.value.code == LLMErrorCode.CONFIGURATION_ERROR


def test_gemini_provider_structured_and_function_calling_mocked() -> None:
    class MockModels:
        def __init__(self) -> None:
            self.last_kwargs: dict[str, Any] = {}

        def generate_content(self, **kwargs: Any) -> Any:
            self.last_kwargs = kwargs
            return SimpleNamespace(
                text='{"status": "ok", "eligible": true, "score": 95}',
                parsed=CandidateSummary(status="ok", eligible=True, score=95),
                model_version="gemini-3.5-flash-lite-001",
                usage_metadata=SimpleNamespace(
                    prompt_token_count=12,
                    candidates_token_count=18,
                    total_token_count=30,
                ),
                candidates=[SimpleNamespace(finish_reason="STOP")],
                function_calls=[
                    SimpleNamespace(id="call_1", name="lookup_shift", args={"shift_id": "s-1"})
                ],
            )

        def list(self) -> list[Any]:
            return []

    mock_models = MockModels()
    mock_client = SimpleNamespace(models=mock_models)
    provider = GeminiProvider(api_key="test-key", client=mock_client)  # type: ignore[arg-type]

    resp = provider.generate(
        LLMRequest(
            prompt="Evaluate candidate",
            response_schema=CandidateSummary,
            tools=[
                ToolDefinition(
                    name="lookup_shift",
                    description="Get shift details",
                    parameters_json_schema={
                        "type": "object",
                        "properties": {"shift_id": {"type": "string"}},
                    },
                )
            ],
        )
    )
    assert resp.provider == "gemini"
    assert resp.parse_as(CandidateSummary).score == 95
    assert resp.tool_calls[0].name == "lookup_shift"
    assert resp.tool_calls[0].arguments == {"shift_id": "s-1"}
    assert resp.usage.total_tokens == 30
    assert mock_models.last_kwargs["config"].http_options.retry_options.attempts == 1


def test_gemini_provider_invalid_structured_output_raises_malformed() -> None:
    mock_models = SimpleNamespace(
        generate_content=lambda **_: SimpleNamespace(
            text='{"status": "ok"}',
            parsed=None,
            usage_metadata=None,
            candidates=[],
            function_calls=[],
        ),
        list=lambda: [],
    )
    provider = GeminiProvider(
        api_key="test-key",
        client=SimpleNamespace(models=mock_models),  # type: ignore[arg-type]
    )
    with pytest.raises(LLMError) as exc_info:
        provider.generate(LLMRequest(prompt="test", response_schema=CandidateSummary))
    assert exc_info.value.code == LLMErrorCode.MALFORMED_OUTPUT


@pytest.mark.parametrize(
    ("status_code", "message", "expected_code", "expected_retryable"),
    [
        (400, "invalid argument", LLMErrorCode.INVALID_REQUEST, False),
        (401, "unauthorized", LLMErrorCode.AUTHENTICATION_ERROR, False),
        (403, "forbidden", LLMErrorCode.AUTHENTICATION_ERROR, False),
        (429, "rate limit per minute", LLMErrorCode.RATE_LIMITED, True),
        (429, "quota exceeded per day", LLMErrorCode.QUOTA_EXHAUSTED, False),
        (504, "deadline exceeded", LLMErrorCode.TIMEOUT, True),
        (503, "high demand", LLMErrorCode.SERVICE_UNAVAILABLE, True),
    ],
)
def test_gemini_provider_error_classification(
    status_code: int,
    message: str,
    expected_code: LLMErrorCode,
    expected_retryable: bool,
) -> None:
    response = httpx.Response(status_code=status_code, headers={"Retry-After": "3"})
    api_err = genai_errors.APIError(status_code, {"error": {"message": message}}, response)

    def _fail(**_: Any) -> Any:
        raise api_err

    provider = GeminiProvider(
        api_key="test-key",
        client=SimpleNamespace(models=SimpleNamespace(generate_content=_fail, list=list)),  # type: ignore[arg-type]
    )
    with pytest.raises(LLMError) as exc_info:
        provider.generate(LLMRequest(prompt="ping"))
    assert exc_info.value.code == expected_code
    assert exc_info.value.retryable is expected_retryable
    if expected_code == LLMErrorCode.RATE_LIMITED:
        assert exc_info.value.retry_after_seconds == 3.0


def test_groq_provider_missing_key_raises_configuration_error() -> None:
    with pytest.raises(LLMError) as exc_info:
        GroqProvider(api_key=None)
    assert exc_info.value.code == LLMErrorCode.CONFIGURATION_ERROR


def test_groq_provider_structured_and_tool_calls_mocked() -> None:
    completion = SimpleNamespace(
        id="chatcmpl-123",
        model="openai/gpt-oss-20b",
        usage=SimpleNamespace(prompt_tokens=20, completion_tokens=15, total_tokens=35),
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(
                    content='{"status": "ok", "eligible": false, "score": 40}',
                    tool_calls=[
                        SimpleNamespace(
                            id="tc_1",
                            function=SimpleNamespace(
                                name="flag_conflict",
                                arguments='{"reason": "overlap"}',
                            ),
                        )
                    ],
                ),
            )
        ],
    )
    mock_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_: completion))
    )
    provider = GroqProvider(api_key="test-key", client=mock_client)  # type: ignore[arg-type]
    resp = provider.generate(
        LLMRequest(
            prompt="Check candidate",
            response_schema=CandidateSummary,
            tools=[
                ToolDefinition(
                    name="flag_conflict",
                    description="Flag conflict",
                    parameters_json_schema={"type": "object", "properties": {}},
                )
            ],
        )
    )
    assert resp.provider == "groq"
    assert resp.parse_as(CandidateSummary).eligible is False
    assert resp.tool_calls[0].name == "flag_conflict"
    assert resp.tool_calls[0].arguments == {"reason": "overlap"}
    assert resp.usage.total_tokens == 35


def test_groq_provider_auth_timeout_and_rate_limit_errors() -> None:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")

    auth_err = groq.AuthenticationError(
        "invalid key",
        response=httpx.Response(401, request=req),
        body=None,
    )
    rate_err = groq.RateLimitError(
        "rate limited",
        response=httpx.Response(429, headers={"retry-after": "2"}, request=req),
        body=None,
    )
    timeout_err = groq.APITimeoutError(request=req)

    for sdk_exc, expected_code in [
        (auth_err, LLMErrorCode.AUTHENTICATION_ERROR),
        (rate_err, LLMErrorCode.RATE_LIMITED),
        (timeout_err, LLMErrorCode.TIMEOUT),
    ]:

        def _fail(exc: Exception = sdk_exc, **_: Any) -> Any:
            raise exc

        provider = GroqProvider(
            api_key="test-key",
            client=SimpleNamespace(  # type: ignore[arg-type]
                chat=SimpleNamespace(completions=SimpleNamespace(create=_fail))
            ),
        )
        with pytest.raises(LLMError) as exc_info:
            provider.generate(LLMRequest(prompt="ping"))
        assert exc_info.value.code == expected_code
