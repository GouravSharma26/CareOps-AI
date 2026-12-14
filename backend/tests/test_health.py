"""Milestone 0 tests for health endpoints, safe config defaults, and logging redaction."""

from fastapi.testclient import TestClient

from app.infrastructure.config import Settings
from app.main import create_app
from app.observability.logging import sanitize_log_fields


def test_health_live_and_ready() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))  # type: ignore[call-arg]
    client = TestClient(app)

    live_resp = client.get("/api/v1/health/live")
    assert live_resp.status_code == 200
    live_data = live_resp.json()
    assert live_data["status"] == "ok"
    assert live_data["environment"] == "test"
    assert live_data["simulator_mode"] is True

    ready_resp = client.get("/api/v1/health/ready")
    assert ready_resp.status_code == 200
    assert ready_resp.json()["status"] == "ok"


def test_version_and_correlation_headers() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))  # type: ignore[call-arg]
    client = TestClient(app)

    resp = client.get("/api/v1/version", headers={"X-Correlation-ID": "corr-123"})
    assert resp.status_code == 200
    assert resp.headers["X-Correlation-ID"] == "corr-123"
    assert "X-Request-ID" in resp.headers
    payload = resp.json()
    assert payload["llm_provider"] == "fake"
    assert payload["simulator_mode"] is True


def test_openapi_schema_available() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))  # type: ignore[call-arg]
    client = TestClient(app)

    resp = client.get("/api/v1/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()
    assert "/api/v1/health/live" in schema["paths"]


def test_sanitize_log_fields_redacts_secrets() -> None:
    cleaned = sanitize_log_fields(
        {
            "workflow_id": "wf-1",
            "api_key": "super-secret",
            "authorization": "Bearer abc",
        }
    )
    assert cleaned["workflow_id"] == "wf-1"
    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["authorization"] == "[REDACTED]"
