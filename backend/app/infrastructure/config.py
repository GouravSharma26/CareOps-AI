"""Typed application settings loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["fake", "gemini", "groq"]

_LOCAL_DEV_SECRET_MARKERS = (
    "local-dev-only",
    "change-before-staging",
    "changeme",
    "replace-with",
)


def _has_secret(value: SecretStr | None) -> bool:
    return value is not None and bool(value.get_secret_value().strip())


class Settings(BaseSettings):
    """Application configuration with safe synthetic-first defaults and secret validation."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "CareOps AI"
    app_env: Literal["local", "test", "staging", "production"] = "local"
    app_version: str = "0.1.0"

    database_url: SecretStr = Field(
        default=SecretStr("postgresql+psycopg://careops:careops_dev_only@localhost:5432/careops_ai")
    )
    neon_database_url: SecretStr | None = None
    redis_url: SecretStr = Field(default=SecretStr("redis://localhost:6379/0"))
    auth_secret_key: SecretStr = Field(default=SecretStr("local-dev-only-change-before-staging"))
    auth_access_token_expire_minutes: int = Field(default=30, ge=1, le=1440)
    auth_login_rate_limit_max_attempts: int = Field(default=10, ge=1, le=1000)
    auth_login_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)

    # LLM provider & budget controls
    llm_provider: ProviderName = "fake"
    llm_fallback_provider: ProviderName | None = None
    llm_fallback_enabled: bool = False
    llm_api_key: SecretStr | None = None
    llm_model: str = "fake-deterministic-v1"
    llm_timeout_seconds: int = Field(default=30, ge=1, le=300)
    llm_max_retries: int = Field(default=2, ge=0, le=10)
    llm_workflow_deadline_seconds: float = Field(default=60.0, gt=0.0, le=600.0)
    llm_max_calls_per_workflow: int = Field(default=10, ge=1, le=100)
    llm_max_output_tokens: int = Field(default=1024, ge=1, le=32768)
    llm_allow_paid_usage: bool = False

    # Gemini settings (3 retries after initial attempt => max 4 attempts)
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    gemini_lite_model: str = "gemini-3.5-flash-lite"
    gemini_max_retries: int = Field(default=3, ge=0, le=10)
    gemini_busy_backoff_base_seconds: float = Field(default=1.0, ge=0.0, le=30.0)

    # Groq settings and free-tier verification gate
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-20b"
    groq_free_tier_verified: bool = False
    groq_verified_free_models: str = "openai/gpt-oss-20b"

    simulator_mode: bool = True
    cors_origins: str = "http://localhost:5173"
    otel_exporter_otlp_endpoint: str = ""

    @model_validator(mode="after")
    def validate_security_and_providers(self) -> "Settings":
        """Validate provider credentials and forbid local dev secrets in production/staging."""
        self._validate_provider_credentials(self.llm_provider)

        if self.llm_fallback_enabled:
            if self.llm_fallback_provider is None:
                raise ValueError(
                    "LLM_FALLBACK_PROVIDER must be set when LLM_FALLBACK_ENABLED is true"
                )
            if self.llm_fallback_provider == self.llm_provider:
                raise ValueError("LLM_FALLBACK_PROVIDER must differ from LLM_PROVIDER")
            self._validate_provider_credentials(self.llm_fallback_provider)

        if self.app_env in {"staging", "production"}:
            auth_val = self.auth_secret_key.get_secret_value()
            if len(auth_val) < 32 or any(m in auth_val.lower() for m in _LOCAL_DEV_SECRET_MARKERS):
                raise ValueError(
                    "AUTH_SECRET_KEY must be at least 32 characters and not a local dev placeholder"
                )

        if self.app_env == "production":
            db_val = self.database_url.get_secret_value().lower()
            if "careops_dev_only" in db_val or "@localhost" in db_val or "@127.0.0.1" in db_val:
                raise ValueError(
                    "DATABASE_URL cannot use local dev credentials or localhost in production"
                )

        return self

    def _validate_provider_credentials(self, provider: ProviderName) -> None:
        if provider == "gemini" and not (
            _has_secret(self.gemini_api_key) or _has_secret(self.llm_api_key)
        ):
            raise ValueError("GEMINI_API_KEY is required when provider 'gemini' is enabled")
        if provider == "groq" and not (
            _has_secret(self.groq_api_key) or _has_secret(self.llm_api_key)
        ):
            raise ValueError("GROQ_API_KEY is required when provider 'groq' is enabled")

    @property
    def resolved_gemini_model(self) -> str:
        """Return configured Gemini model, supporting GEMINI_MODEL or LLM_MODEL."""
        if self.gemini_model and self.gemini_model.strip():
            return self.gemini_model.strip()
        if self.llm_provider == "gemini" and self.llm_model != "fake-deterministic-v1":
            return self.llm_model
        return "gemini-3.5-flash-lite"

    @property
    def resolved_gemini_api_key(self) -> str | None:
        """Return Gemini API key string if configured."""
        if self.gemini_api_key is not None and self.gemini_api_key.get_secret_value().strip():
            return self.gemini_api_key.get_secret_value().strip()
        if self.llm_api_key is not None and self.llm_api_key.get_secret_value().strip():
            return self.llm_api_key.get_secret_value().strip()
        return None

    @property
    def resolved_groq_api_key(self) -> str | None:
        """Return Groq API key string if configured."""
        if self.groq_api_key is not None and self.groq_api_key.get_secret_value().strip():
            return self.groq_api_key.get_secret_value().strip()
        if self.llm_api_key is not None and self.llm_api_key.get_secret_value().strip():
            return self.llm_api_key.get_secret_value().strip()
        return None

    @property
    def groq_verified_free_model_list(self) -> list[str]:
        """Return configured Groq models verified under the project's free allowance."""
        return [m.strip() for m in self.groq_verified_free_models.split(",") if m.strip()]

    def max_retries_for(self, provider: ProviderName) -> int:
        """Return retry budget (additional attempts after initial call) for `provider`."""
        if provider == "gemini":
            return self.gemini_max_retries
        return self.llm_max_retries

    @property
    def cors_origin_list(self) -> list[str]:
        """Return parsed non-empty CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
