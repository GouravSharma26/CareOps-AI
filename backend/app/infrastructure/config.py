"""Typed application settings loaded from environment variables."""

import ipaddress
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
    auth_jwt_issuer: str = "careops-ai"
    auth_jwt_audience: str = "careops-ai-api"
    auth_access_token_expire_minutes: int = Field(default=15, ge=1, le=120)
    auth_login_rate_limit_max_attempts: int = Field(default=10, ge=1, le=1000)
    auth_login_rate_limit_ip_max_attempts: int = Field(default=25, ge=1, le=5000)
    auth_login_rate_limit_account_max_attempts: int = Field(default=10, ge=1, le=1000)
    auth_login_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    auth_rate_limit_max_keys: int = Field(default=10_000, ge=100, le=1_000_000)
    auth_session_cookie_name: str = "careops_session"
    auth_csrf_cookie_name: str = "careops_csrf"
    auth_csrf_header_name: str = "X-CSRF-Token"
    auth_cookie_secure: bool | None = None
    auth_cookie_samesite: Literal["lax", "strict", "none"] | None = None
    trusted_proxy_ips: str = ""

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
            if not self.resolved_cookie_secure:
                raise ValueError("AUTH_COOKIE_SECURE cannot be false in production")
            origins = self.cors_origin_list
            if not origins or "*" in origins or any(not o.startswith("https://") for o in origins):
                raise ValueError(
                    "Production CORS_ORIGINS must contain explicit https:// origins only"
                )

        if self.resolved_cookie_samesite == "none" and not self.resolved_cookie_secure:
            raise ValueError("SameSite=None cookies require AUTH_COOKIE_SECURE=true")

        # Validate trusted proxy CIDR syntax early at startup.
        _ = self.trusted_proxy_networks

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
        """Return parsed non-empty CORS origins normalized without trailing slashes."""
        return [
            origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip()
        ]

    @property
    def resolved_cookie_secure(self) -> bool:
        """Default to Secure cookies in staging/production while keeping HTTP local dev working."""
        if self.auth_cookie_secure is not None:
            return self.auth_cookie_secure
        return self.app_env in {"staging", "production"}

    @property
    def resolved_cookie_samesite(self) -> Literal["lax", "strict", "none"]:
        """Default to SameSite=None for cross-origin Pages/Render production and Lax locally."""
        if self.auth_cookie_samesite is not None:
            return self.auth_cookie_samesite
        if self.app_env in {"staging", "production"}:
            return "none"
        return "lax"

    @property
    def trusted_proxy_networks(
        self,
    ) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        """Parse configured trusted reverse-proxy IPs or CIDRs for X-Forwarded-For handling."""
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for entry in self.trusted_proxy_ips.split(","):
            trimmed = entry.strip()
            if not trimmed:
                continue
            networks.append(ipaddress.ip_network(trimmed, strict=False))
        return networks


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
