"""Offline unit tests for Milestone 4 agents, contracts, DSN handling, & OpenAPI routes."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

from pydantic import SecretStr

from app.agents import (
    ShiftMonitorAgent,
    ShiftMonitorInput,
    list_registered_agent_contracts,
)
from app.infrastructure.config import Settings
from app.llm.errors import LLMError, LLMErrorCode
from app.llm.gateway import LLMGateway
from app.main import create_app
from app.orchestration.checkpointer import to_libpq_dsn


def test_agent_registry_exposes_bounded_contracts() -> None:
    contracts = list_registered_agent_contracts()
    names = [c.agent_name for c in contracts]
    assert names == [
        "shift_monitor",
        "caregiver_matching",
        "compliance",
        "scheduling_optimizer",
        "communication",
    ]
    for contract in contracts:
        assert contract.version
        assert contract.purpose
        assert len(contract.non_goals) >= 1
        assert len(contract.allowed_tools) >= 1
        assert "create_or_confirm_shift_assignment" in contract.forbidden_actions


def test_to_libpq_dsn_converts_driver_prefix_and_preserves_ssl() -> None:
    local_dsn = to_libpq_dsn("postgresql+psycopg://careops:pw@localhost:5437/careops_ai")
    assert local_dsn == "postgresql://careops:pw@localhost:5437/careops_ai"

    neon_dsn = to_libpq_dsn("postgresql+psycopg://user:pw@ep-example.neon.tech/neondb")
    assert neon_dsn.startswith("postgresql://user:pw@ep-example.neon.tech/neondb")
    assert "sslmode=require" in neon_dsn


def test_shift_monitor_deterministic_llm_optional_and_graceful_fallback() -> None:
    agency_id = uuid4()
    shift_id = uuid4()
    event_id = uuid4()
    start_at = datetime(2027, 1, 12, 13, 0, tzinfo=UTC)
    end_at = start_at + timedelta(hours=4)

    toolset = MagicMock()
    toolset.get_shift_operational_context.return_value = {
        "shift_id": shift_id,
        "agency_id": agency_id,
        "external_ref": "SHF-M4-UNIT",
        "shift_status": "uncovered",
        "urgency": "high",
        "required_staff_count": 1,
        "confirmed_staff_count": 0,
        "proposed_staff_count": 0,
        "cancelled_assignment_count": 1,
        "shift_version": 2,
        "service_region": "North",
        "start_at": start_at,
        "end_at": end_at,
        "event_id": event_id,
        "event_type": "caregiver_cancellation",
        "event_payload": {"reason": "caregiver_illness_sudden"},
    }

    settings = Settings(
        app_env="test",
        llm_provider="fake",
        llm_fallback_enabled=False,
        llm_allow_paid_usage=False,
        database_url=SecretStr("postgresql+psycopg://careops:pw@localhost:5432/careops_ai"),
        auth_secret_key=SecretStr("unit-test-only-secret-key-32-chars!!"),
    )
    gateway = LLMGateway(settings=settings)
    agent = ShiftMonitorAgent(toolset=toolset, llm_gateway=gateway)

    # 1) Optional LLM monitor enabled with fake deterministic gateway
    out_llm, meta_llm = agent.run(
        ShiftMonitorInput(
            agency_id=agency_id,
            shift_id=shift_id,
            trigger_event_id=event_id,
            workflow_id="wf-unit-1",
            use_llm_monitor=True,
        )
    )
    assert out_llm.recovery_required is True
    assert out_llm.event_classification == "CAREGIVER_CANCELLATION"
    assert out_llm.used_llm is True
    assert meta_llm.model_provider == "fake"
    assert meta_llm.error_code is None

    # 2) LLM outage degrades deterministically without losing recovery classification
    failing_gw = MagicMock()
    failing_gw.generate.side_effect = LLMError(
        code=LLMErrorCode.SERVICE_UNAVAILABLE,
        message="Upstream simulated busy",
        provider="fake",
        retryable=True,
    )
    degraded_agent = ShiftMonitorAgent(toolset=toolset, llm_gateway=failing_gw)
    out_deg, meta_deg = degraded_agent.run(
        ShiftMonitorInput(
            agency_id=agency_id,
            shift_id=shift_id,
            trigger_event_id=event_id,
            workflow_id="wf-unit-2",
            use_llm_monitor=True,
        )
    )
    assert out_deg.recovery_required is True
    assert out_deg.used_llm is False
    assert meta_deg.error_code == "LLM_MONITOR_FALLBACK_DETERMINISTIC"
    assert meta_deg.model_provider == "deterministic"

    # 3) Cancelled shift skips recovery cleanly even if use_llm_monitor=True
    toolset.get_shift_operational_context.return_value = {
        **toolset.get_shift_operational_context.return_value,
        "shift_status": "cancelled",
        "event_type": "shift_cancelled",
    }
    out_cancel, _ = agent.run(
        ShiftMonitorInput(
            agency_id=agency_id,
            shift_id=shift_id,
            use_llm_monitor=True,
        )
    )
    assert out_cancel.recovery_required is False
    assert out_cancel.event_classification == "SHIFT_CANCELLED"


def test_shift_monitor_privacy_minimization_strips_pii_from_llm_prompt_and_traces() -> None:
    agency_id = uuid4()
    shift_id = uuid4()
    event_id = uuid4()
    start_at = datetime(2027, 1, 14, 13, 0, tzinfo=UTC)
    end_at = start_at + timedelta(hours=4)
    sensitive_reason = (
        "Jane Doe (+1-555-867-5309) at 742 Evergreen Terrace had chest pain / flu symptoms"
    )

    toolset = MagicMock()
    toolset.get_shift_operational_context.return_value = {
        "shift_id": shift_id,
        "agency_id": agency_id,
        "external_ref": "SHF-M4-PRIV",
        "shift_status": "uncovered",
        "urgency": "high",
        "required_staff_count": 1,
        "confirmed_staff_count": 0,
        "proposed_staff_count": 0,
        "cancelled_assignment_count": 1,
        "shift_version": 2,
        "service_region": "North",
        "start_at": start_at,
        "end_at": end_at,
        "event_id": event_id,
        "event_type": "caregiver_cancellation",
        "event_payload": {"reason": sensitive_reason},
    }

    settings = Settings(
        app_env="test",
        llm_provider="fake",
        llm_fallback_enabled=False,
        llm_allow_paid_usage=False,
        database_url=SecretStr("postgresql+psycopg://careops:pw@localhost:5432/careops_ai"),
        auth_secret_key=SecretStr("unit-test-only-secret-key-32-chars!!"),
    )
    real_gateway = LLMGateway(settings=settings)
    captured_prompts: list[str] = []

    class _SpyGateway:
        def generate(self, req: object) -> object:
            captured_prompts.append(str(getattr(req, "prompt", "")))
            return real_gateway.generate(req)  # type: ignore[arg-type]

    agent = ShiftMonitorAgent(toolset=toolset, llm_gateway=_SpyGateway())  # type: ignore[arg-type]
    out, meta = agent.run(
        ShiftMonitorInput(
            agency_id=agency_id,
            shift_id=shift_id,
            trigger_event_id=event_id,
            workflow_id="wf-priv-1",
            reason_hint=sensitive_reason,
            use_llm_monitor=True,
        )
    )
    assert len(captured_prompts) == 1
    sent = captured_prompts[0]
    for leaked in ("Jane Doe", "555-867-5309", "Evergreen", "chest pain"):
        assert leaked not in sent
        assert leaked not in out.summary
        assert leaked not in (out.llm_note or "")
        assert leaked not in str(meta.output_payload)
    assert "reason_category=caregiver_illness" in sent
    assert out.reason_category == "caregiver_illness"


def test_openapi_includes_milestone_4_workflow_and_agent_routes() -> None:
    app = create_app(
        Settings(
            app_env="test",
            llm_provider="fake",
            database_url=SecretStr("postgresql+psycopg://careops:pw@localhost:5432/careops_ai"),
            auth_secret_key=SecretStr("unit-test-only-secret-key-32-chars!!"),
        )
    )
    schema = app.openapi()
    paths = set(schema["paths"].keys())
    expected = {
        "/api/v1/workflows/shift-recovery",
        "/api/v1/workflows",
        "/api/v1/workflows/{workflow_id}",
        "/api/v1/workflows/{workflow_id}/trace",
        "/api/v1/workflows/{workflow_id}/resume",
        "/api/v1/workflows/{workflow_id}/events",
        "/api/v1/agents",
        "/api/v1/agents/{agent_id}/executions",
    }
    missing = expected - paths
    assert not missing, f"Missing Milestone 4 OpenAPI routes: {sorted(missing)}"
    cancel_schema = schema["components"]["schemas"]["ShiftCancelResponse"]["properties"]
    assert "workflow_id" in cancel_schema
    assert "workflow_status" in cancel_schema
    assert "recommendation_id" in cancel_schema
