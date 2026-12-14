"""Unit tests for LLMGateway Gemini retries, Groq failover, free-tier gates, and metrics."""

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from google.genai import errors as genai_errors
from pydantic import BaseModel, SecretStr

from app.infrastructure.config import Settings
from app.llm.budgets import WorkflowBudgetTracker
from app.llm.errors import LLMError, LLMErrorCode
from app.llm.gateway import LLMGateway
from app.llm.providers.fake import FakeLLMProvider
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.groq import GroqProvider
from app.llm.registry import ProviderRegistry
from app.llm.schemas import LLMRequest, LLMResponse, ToolDefinition, UsageMetadata
from app.llm.usage import InMemoryUsageStore


class RecoveryDecision(BaseModel):
    action: str
    confidence_note: str
    eligible: bool


def _base_settings(
    *,
    fallback_enabled: bool = True,
    allow_paid: bool = False,
    groq_free_verified: bool = True,
    groq_model: str = "openai/gpt-oss-20b",
    gemini_max_retries: int = 3,
    backoff_base: float = 1.0,
    workflow_deadline: float = 60.0,
) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_provider="gemini",
        llm_model="gemini-3.5-flash-lite",
        gemini_api_key=SecretStr("AIzaDummy"),
        gemini_max_retries=gemini_max_retries,
        gemini_busy_backoff_base_seconds=backoff_base,
        llm_fallback_provider="groq",
        llm_fallback_enabled=fallback_enabled,
        groq_api_key=SecretStr("gsk_Dummy"),
        groq_model=groq_model,
        groq_free_tier_verified=groq_free_verified,
        llm_allow_paid_usage=allow_paid,
        llm_max_retries=0,
        llm_workflow_deadline_seconds=workflow_deadline,
    )


def _busy_503() -> LLMError:
    return LLMError(
        code=LLMErrorCode.SERVICE_UNAVAILABLE,
        message="503 UNAVAILABLE",
        provider="gemini",
        retryable=True,
        fallback_eligible=True,
        status_code=503,
        error_category="service_unavailable",
    )


def _structured_success(provider: str, model: str, request_id: str) -> LLMResponse:
    return LLMResponse(
        provider=provider,  # type: ignore[arg-type]
        model=model,
        text='{"action": "offer", "confidence_note": "ok", "eligible": true}',
        parsed={"action": "offer", "confidence_note": "ok", "eligible": True},
        usage=UsageMetadata(input_tokens=10, output_tokens=12, total_tokens=22, latency_ms=15.0),
        request_id=request_id,
    )


def test_1_gemini_succeeds_on_initial_attempt_zero_retries() -> None:
    req = LLMRequest(prompt="Analyze shift", workflow_id="wf-1", agent_id="shift_monitor")
    gemini = FakeLLMProvider(
        default_model="gemini-3.5-flash-lite",
        scripted_responses=[_structured_success("gemini", "gemini-3.5-flash-lite", req.request_id)],
    )
    groq_prov = FakeLLMProvider(default_model="openai/gpt-oss-20b")
    sleeps: list[float] = []
    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": groq_prov}),
        sleep_fn=sleeps.append,
        jitter_fn=lambda _a, _b: 0.0,
    )

    resp = gw.generate(req)
    assert resp.provider == "gemini"
    assert resp.fallback_used is False
    assert sleeps == []
    records = gw.usage_store.list_records(workflow_id="wf-1")
    assert len(records) == 1
    assert records[0].attempt_number == 1
    assert records[0].final_status == "succeeded"
    metrics = gw.get_metrics(workflow_id="wf-1")
    assert metrics.gemini_attempts == 1
    assert metrics.gemini_retry_count == 0
    assert metrics.gemini_success_rate == 1.0


@pytest.mark.parametrize(
    ("failures_before_success", "expected_sleeps"),
    [
        (1, [1.0]),
        (2, [1.0, 2.0]),
        (3, [1.0, 2.0, 4.0]),
    ],
)
def test_2_3_4_gemini_retries_one_two_three_times_and_succeeds(
    failures_before_success: int,
    expected_sleeps: list[float],
) -> None:
    req = LLMRequest(prompt="Analyze shift", workflow_id=f"wf-r{failures_before_success}")
    scripted: list[LLMResponse | Exception] = [_busy_503() for _ in range(failures_before_success)]
    scripted.append(_structured_success("gemini", "gemini-3.5-flash-lite", req.request_id))
    gemini = FakeLLMProvider(default_model="gemini-3.5-flash-lite", scripted_responses=scripted)
    sleeps: list[float] = []
    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": FakeLLMProvider()}),
        sleep_fn=sleeps.append,
        jitter_fn=lambda _a, _b: 0.0,
    )

    resp = gw.generate(req)
    assert resp.provider == "gemini"
    assert resp.fallback_used is False
    assert sleeps == expected_sleeps
    records = gw.usage_store.list_records(workflow_id=req.workflow_id)
    assert len(records) == failures_before_success + 1
    assert [r.attempt_number for r in records] == list(range(1, failures_before_success + 2))
    assert all(r.final_status == "retrying" for r in records[:-1])
    assert records[-1].final_status == "succeeded"
    metrics = gw.get_metrics(workflow_id=req.workflow_id)
    assert metrics.gemini_retry_count == failures_before_success
    assert metrics.gemini_503_504_count == failures_before_success
    assert metrics.groq_fallback_count == 0


def test_5_and_6_initial_plus_three_retries_fail_then_groq_succeeds_structured() -> None:
    req = LLMRequest(
        prompt="Classify response",
        response_schema=RecoveryDecision,
        tools=[
            ToolDefinition(
                name="lookup_caregiver",
                description="Lookup caregiver",
                parameters_json_schema={"type": "OBJECT", "properties": {"id": {"type": "STRING"}}},
            )
        ],
        workflow_id="wf-failover",
        agent_id="communication",
    )
    gemini = FakeLLMProvider(
        default_model="gemini-3.5-flash-lite",
        scripted_responses=[_busy_503(), _busy_503(), _busy_503(), _busy_503()],
    )
    completion = SimpleNamespace(
        id="chatcmpl-groq-1",
        model="openai/gpt-oss-20b",
        usage=SimpleNamespace(prompt_tokens=30, completion_tokens=20, total_tokens=50),
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(
                    content=(
                        '{"action": "propose", "confidence_note": "accepted", "eligible": true}'
                    ),
                    tool_calls=[],
                ),
            )
        ],
    )
    captured_groq_kwargs: dict[str, Any] = {}

    def _groq_create(**kwargs: Any) -> Any:
        captured_groq_kwargs.update(kwargs)
        return completion

    groq_prov = GroqProvider(
        api_key="gsk_Dummy",
        default_model="openai/gpt-oss-20b",
        free_tier_verified=True,
        verified_free_models=["openai/gpt-oss-20b"],
        client=SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=_groq_create))
        ),
    )
    sleeps: list[float] = []
    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": groq_prov}),
        sleep_fn=sleeps.append,
        jitter_fn=lambda _a, _b: 0.0,
    )

    resp = gw.generate(req)
    assert resp.provider == "groq"
    assert resp.model == "openai/gpt-oss-20b"
    assert resp.fallback_used is True
    assert resp.parse_as(RecoveryDecision).action == "propose"
    assert sleeps == [1.0, 2.0, 4.0]
    # Verify Gemini uppercase tool schema was normalized for Groq
    assert captured_groq_kwargs["tools"][0]["function"]["parameters"]["type"] == "object"
    assert (
        captured_groq_kwargs["tools"][0]["function"]["parameters"]["properties"]["id"]["type"]
        == "string"
    )

    records = gw.usage_store.list_records(workflow_id="wf-failover")
    assert len(records) == 5
    assert [r.provider for r in records] == ["gemini", "gemini", "gemini", "gemini", "groq"]
    assert [r.attempt_number for r in records] == [1, 2, 3, 4, 1]
    assert records[3].final_status == "failed"
    assert records[4].final_status == "fallback_succeeded"

    metrics = gw.get_metrics(workflow_id="wf-failover")
    assert metrics.gemini_attempts == 4
    assert metrics.gemini_retry_count == 3
    assert metrics.gemini_503_504_count == 4
    assert metrics.groq_fallback_count == 1
    assert metrics.groq_fallback_success_rate == 1.0


def test_7_groq_returns_malformed_output_raises_all_providers_failed() -> None:
    req = LLMRequest(prompt="Classify", response_schema=RecoveryDecision, workflow_id="wf-bad-groq")
    gemini = FakeLLMProvider(scripted_responses=[_busy_503() for _ in range(4)])
    bad_completion = SimpleNamespace(
        id="chatcmpl-bad",
        model="openai/gpt-oss-20b",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"action": "only_one_field"}', tool_calls=[]),
            )
        ],
    )
    groq_prov = GroqProvider(
        api_key="gsk_Dummy",
        free_tier_verified=True,
        client=SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_: bad_completion))
        ),
    )
    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": groq_prov}),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(LLMError) as exc_info:
        gw.generate(req)
    assert exc_info.value.code == LLMErrorCode.ALL_PROVIDERS_FAILED
    metrics = gw.get_metrics(workflow_id="wf-bad-groq")
    assert metrics.groq_fallback_count == 1
    assert metrics.groq_fallback_success_rate == 0.0


def test_8_groq_also_fails_raises_all_providers_failed() -> None:
    req = LLMRequest(prompt="Classify", workflow_id="wf-both-fail")
    gemini = FakeLLMProvider(scripted_responses=[_busy_503() for _ in range(4)])
    groq_prov = FakeLLMProvider(
        default_model="openai/gpt-oss-20b",
        scripted_responses=[
            LLMError(
                code=LLMErrorCode.SERVICE_UNAVAILABLE,
                message="Groq down",
                provider="groq",
                retryable=False,
                fallback_eligible=False,
                status_code=503,
            )
        ],
    )
    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": groq_prov}),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(LLMError) as exc_info:
        gw.generate(req)
    assert exc_info.value.code == LLMErrorCode.ALL_PROVIDERS_FAILED
    assert gw.get_metrics(workflow_id="wf-both-fail").groq_fallback_success_rate == 0.0


def test_9_http_429_with_retry_after_respects_delay_and_retries() -> None:
    req = LLMRequest(prompt="Analyze", workflow_id="wf-429-ra")
    response = httpx.Response(status_code=429, headers={"Retry-After": "3"})
    api_err = genai_errors.APIError(
        429,
        {"error": {"message": "Rate limit exceeded per minute. Try again in 3s."}},
        response,
    )

    calls = 0

    def _gen(**_: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise api_err
        return SimpleNamespace(
            text="ok",
            parsed=None,
            model_version="gemini-3.5-flash-lite",
            usage_metadata=SimpleNamespace(
                prompt_token_count=4, candidates_token_count=2, total_token_count=6
            ),
            candidates=[SimpleNamespace(finish_reason="STOP")],
            function_calls=[],
        )

    gemini = GeminiProvider(
        api_key="AIzaDummy",
        client=SimpleNamespace(models=SimpleNamespace(generate_content=_gen, list=list)),  # type: ignore[arg-type]
    )
    sleeps: list[float] = []
    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": FakeLLMProvider()}),
        sleep_fn=sleeps.append,
        jitter_fn=lambda _a, _b: 0.0,
    )

    resp = gw.generate(req)
    assert resp.text == "ok"
    assert calls == 2
    assert sleeps == [3.0]


def test_10_exhausted_gemini_daily_quota_switches_to_groq_immediately() -> None:
    req = LLMRequest(prompt="Analyze", workflow_id="wf-daily-quota")
    api_err = genai_errors.APIError(
        429,
        {"error": {"message": "Quota exceeded for quota metric generate_requests per day."}},
        httpx.Response(status_code=429),
    )

    def _fail_quota(**_: Any) -> Any:
        raise api_err

    gemini = GeminiProvider(
        api_key="AIzaDummy",
        client=SimpleNamespace(models=SimpleNamespace(generate_content=_fail_quota, list=list)),  # type: ignore[arg-type]
    )
    groq_prov = FakeLLMProvider(
        default_model="openai/gpt-oss-20b",
        scripted_responses=[_structured_success("groq", "openai/gpt-oss-20b", req.request_id)],
    )
    sleeps: list[float] = []
    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": groq_prov}),
        sleep_fn=sleeps.append,
    )

    resp = gw.generate(req)
    assert resp.provider == "groq"
    assert resp.fallback_used is True
    assert sleeps == []
    records = gw.usage_store.list_records(workflow_id="wf-daily-quota")
    assert [r.provider for r in records] == ["gemini", "groq"]
    assert gw.get_metrics(workflow_id="wf-daily-quota").gemini_quota_exhaustion_count == 1


def test_11_invalid_gemini_credentials_do_not_retry_or_fallback() -> None:
    req = LLMRequest(prompt="Analyze", workflow_id="wf-bad-auth")
    gemini = FakeLLMProvider(
        scripted_responses=[
            LLMError(
                code=LLMErrorCode.AUTHENTICATION_ERROR,
                message="401 invalid api key",
                provider="gemini",
                retryable=False,
                fallback_eligible=False,
                status_code=401,
            )
        ]
    )
    groq_calls = 0

    class _CountingGroq(FakeLLMProvider):
        def generate(self, request: LLMRequest) -> LLMResponse:
            nonlocal groq_calls
            groq_calls += 1
            return super().generate(request)

    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": _CountingGroq()}),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(LLMError) as exc_info:
        gw.generate(req)
    assert exc_info.value.code == LLMErrorCode.AUTHENTICATION_ERROR
    assert groq_calls == 0
    assert len(gw.usage_store.list_records(workflow_id="wf-bad-auth")) == 1


def test_12_invalid_request_does_not_trigger_retries_or_fallback() -> None:
    req = LLMRequest(prompt="Analyze", workflow_id="wf-bad-req")
    gemini = FakeLLMProvider(
        scripted_responses=[
            LLMError(
                code=LLMErrorCode.INVALID_REQUEST,
                message="400 invalid schema",
                provider="gemini",
                retryable=False,
                fallback_eligible=False,
                status_code=400,
            )
        ]
    )
    gw = LLMGateway(
        settings=_base_settings(),
        registry=ProviderRegistry({"gemini": gemini, "groq": FakeLLMProvider()}),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(LLMError) as exc_info:
        gw.generate(req)
    assert exc_info.value.code == LLMErrorCode.INVALID_REQUEST
    assert len(gw.usage_store.list_records(workflow_id="wf-bad-req")) == 1


def test_13_fallback_disabled_prevents_groq_calls() -> None:
    req = LLMRequest(prompt="Analyze", workflow_id="wf-fb-off")
    gemini = FakeLLMProvider(scripted_responses=[_busy_503() for _ in range(4)])
    groq_calls = 0

    class _CountingGroq(FakeLLMProvider):
        def generate(self, request: LLMRequest) -> LLMResponse:
            nonlocal groq_calls
            groq_calls += 1
            return super().generate(request)

    gw = LLMGateway(
        settings=_base_settings(fallback_enabled=False),
        registry=ProviderRegistry({"gemini": gemini, "groq": _CountingGroq()}),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(LLMError) as exc_info:
        gw.generate(req)
    assert exc_info.value.code == LLMErrorCode.SERVICE_UNAVAILABLE
    assert groq_calls == 0
    assert len(gw.usage_store.list_records(workflow_id="wf-fb-off")) == 4


def test_14_paid_usage_disabled_prevents_metered_or_unverified_fallback() -> None:
    req = LLMRequest(prompt="Analyze", workflow_id="wf-paid-block", agent_id="communication")
    gemini = FakeLLMProvider(scripted_responses=[_busy_503() for _ in range(4)])
    groq_calls = 0

    class _CountingGroq(FakeLLMProvider):
        def generate(self, request: LLMRequest) -> LLMResponse:
            nonlocal groq_calls
            groq_calls += 1
            return super().generate(request)

    gw = LLMGateway(
        settings=_base_settings(allow_paid=False, groq_free_verified=False),
        registry=ProviderRegistry({"gemini": gemini, "groq": _CountingGroq()}),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(LLMError) as exc_info:
        gw.generate(req)
    assert exc_info.value.code == LLMErrorCode.FALLBACK_UNAVAILABLE
    assert exc_info.value.coordinator_notification_required is True
    assert exc_info.value.workflow_resumable is True
    assert groq_calls == 0
    records = gw.usage_store.list_records(workflow_id="wf-paid-block")
    assert records[-1].error_code == "FALLBACK_UNAVAILABLE"
    assert records[-1].final_status == "fallback_unavailable"
    assert gw.get_metrics(workflow_id="wf-paid-block").groq_fallback_unavailable_count == 1


def test_15_fake_provider_remains_deterministic() -> None:
    settings = Settings(_env_file=None, llm_provider="fake")  # type: ignore[call-arg]
    gw = LLMGateway(settings=settings, registry=ProviderRegistry({"fake": FakeLLMProvider()}))
    r1 = gw.generate(LLMRequest(prompt="Deterministic test", response_schema=RecoveryDecision))
    r2 = gw.generate(LLMRequest(prompt="Deterministic test", response_schema=RecoveryDecision))
    assert r1.provider == "fake"
    assert r1.simulator_mode is True
    assert r1.parsed == r2.parsed


def test_workflow_deadline_precedes_retry_delays() -> None:
    req = LLMRequest(prompt="Analyze", workflow_id="wf-deadline", workflow_deadline_seconds=1.5)
    gemini = FakeLLMProvider(scripted_responses=[_busy_503(), _busy_503(), _busy_503()])
    groq_prov = FakeLLMProvider(
        default_model="openai/gpt-oss-20b",
        scripted_responses=[_structured_success("groq", "openai/gpt-oss-20b", req.request_id)],
    )
    now = 100.0
    sleeps: list[float] = []

    def _monotonic() -> float:
        return now

    def _sleep(sec: float) -> None:
        nonlocal now
        sleeps.append(sec)
        now += sec

    gw = LLMGateway(
        settings=_base_settings(workflow_deadline=1.5),
        registry=ProviderRegistry({"gemini": gemini, "groq": groq_prov}),
        sleep_fn=_sleep,
        monotonic_fn=_monotonic,
        jitter_fn=lambda _a, _b: 0.0,
    )

    # Attempt 1 fails (0s elapsed, remaining 1.5s) -> sleeps 1.0s (now=101.0, remaining=0.5s).
    # Attempt 2 fails -> next backoff (2.0s) > remaining (0.5s), so retries stop & Groq runs!
    resp = gw.generate(req)
    assert resp.provider == "groq"
    assert sleeps == [1.0]


def test_workflow_budget_exhaustion_and_usage_privacy() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_provider="fake",
        llm_max_calls_per_workflow=2,
    )
    usage_store = InMemoryUsageStore()
    tracker = WorkflowBudgetTracker(max_calls_per_workflow=2)
    gw = LLMGateway(
        settings=settings,
        registry=ProviderRegistry({"fake": FakeLLMProvider()}),
        budget_tracker=tracker,
        usage_store=usage_store,
    )

    prompt_marker = "Sensitive synthetic prompt xyz"
    gw.generate(LLMRequest(prompt=prompt_marker, workflow_id="wf-budget"))
    gw.generate(LLMRequest(prompt=prompt_marker, workflow_id="wf-budget"))

    with pytest.raises(LLMError) as exc_info:
        gw.generate(LLMRequest(prompt=prompt_marker, workflow_id="wf-budget"))
    assert exc_info.value.code == LLMErrorCode.BUDGET_EXHAUSTED

    records = usage_store.list_records(workflow_id="wf-budget")
    assert len(records) == 2
    serialized = str([r.model_dump() for r in records])
    assert prompt_marker not in serialized
