"""Unit tests for secure environment settings and secret redaction."""

import pytest
from pydantic import SecretStr, ValidationError

from app.infrastructure.config import Settings
from app.observability.logging import redact_sensitive_text, sanitize_log_fields


def test_default_settings_use_fake_provider_and_simulator_mode() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.llm_provider == "fake"
    assert settings.llm_fallback_enabled is False
    assert settings.simulator_mode is True
    assert settings.llm_allow_paid_usage is False


def test_missing_gemini_key_rejected_when_gemini_selected() -> None:
    with pytest.raises(ValidationError, match="GEMINI_API_KEY"):
        Settings(_env_file=None, llm_provider="gemini")  # type: ignore[call-arg]


def test_missing_groq_key_rejected_when_groq_selected() -> None:
    with pytest.raises(ValidationError, match="GROQ_API_KEY"):
        Settings(_env_file=None, llm_provider="groq")  # type: ignore[call-arg]


def test_fallback_enabled_requires_distinct_configured_provider() -> None:
    with pytest.raises(ValidationError, match="GROQ_API_KEY"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            llm_provider="gemini",
            gemini_api_key=SecretStr("AIzaFakeKey1234567890"),
            llm_fallback_enabled=True,
            llm_fallback_provider="groq",
        )


def test_production_rejects_local_dev_auth_secret_and_local_db() -> None:
    with pytest.raises(ValidationError, match="AUTH_SECRET_KEY"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            app_env="production",
            auth_secret_key=SecretStr("local-dev-only-change-before-staging"),
            database_url=SecretStr("postgresql+psycopg://user:strongpass@db.example.com:5432/prod"),
        )

    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            app_env="production",
            auth_secret_key=SecretStr("x" * 40),
            database_url=SecretStr(
                "postgresql+psycopg://careops:careops_dev_only@localhost:5432/db"
            ),
        )


def test_secret_redaction_in_logs_and_urls() -> None:
    scrubbed = redact_sensitive_text(
        "Failed connecting postgresql+psycopg://careops:supersecret@ep-1.neon.tech/neondb "
        "with AIzaFakeGeminiKey1234567890 and gsk_FakeGroqKey1234567890"
    )
    assert "supersecret" not in scrubbed
    assert "AIzaFakeGeminiKey" not in scrubbed
    assert "gsk_FakeGroqKey" not in scrubbed
    assert "[REDACTED]" in scrubbed
    assert "[REDACTED_KEY]" in scrubbed

    cleaned = sanitize_log_fields(
        {
            "gemini_api_key": "secret-1",
            "groq_api_key": "secret-2",
            "neon_database_url": "postgresql+psycopg://u:p@host/db",
            "nested": {"db_password": "pw", "safe": "ok"},
        }
    )
    assert cleaned["gemini_api_key"] == "[REDACTED]"
    assert cleaned["groq_api_key"] == "[REDACTED]"
    assert cleaned["neon_database_url"] == "[REDACTED]"
    assert cleaned["nested"]["db_password"] == "[REDACTED]"  # noqa: S105
    assert cleaned["nested"]["safe"] == "ok"
