"""Typed application settings loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration with safe synthetic-first defaults."""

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
    redis_url: SecretStr = Field(default=SecretStr("redis://localhost:6379/0"))
    auth_secret_key: SecretStr = Field(default=SecretStr("local-dev-only-change-before-staging"))

    llm_provider: str = "fake"
    llm_api_key: SecretStr | None = None
    llm_model: str = "fake-deterministic-v1"
    llm_timeout_seconds: int = Field(default=30, ge=1, le=300)
    llm_max_retries: int = Field(default=2, ge=0, le=10)

    simulator_mode: bool = True
    cors_origins: str = "http://localhost:5173"
    otel_exporter_otlp_endpoint: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        """Return parsed non-empty CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
