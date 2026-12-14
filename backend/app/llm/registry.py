"""Registry for configuring and looking up LLM provider adapters."""

from app.infrastructure.config import ProviderName, Settings
from app.llm.base import LLMProvider
from app.llm.errors import LLMError, LLMErrorCode
from app.llm.providers.fake import FakeLLMProvider
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.groq import GroqProvider


class ProviderRegistry:
    """Builds and resolves named LLM provider adapters from Settings."""

    def __init__(self, providers: dict[ProviderName, LLMProvider] | None = None) -> None:
        self._providers: dict[ProviderName, LLMProvider] = dict(providers or {})

    def register(self, name: ProviderName, provider: LLMProvider) -> None:
        """Register or override a provider adapter."""
        self._providers[name] = provider

    def get(self, name: ProviderName) -> LLMProvider:
        """Return registered provider or raise CONFIGURATION_ERROR."""
        if name not in self._providers:
            raise LLMError(
                code=LLMErrorCode.CONFIGURATION_ERROR,
                message=f"LLM provider '{name}' is not registered or configured",
                provider=name,
                retryable=False,
                fallback_eligible=False,
            )
        return self._providers[name]

    def has(self, name: ProviderName) -> bool:
        """Return whether a provider adapter is registered."""
        return name in self._providers

    @classmethod
    def from_settings(cls, settings: Settings) -> "ProviderRegistry":
        """Build a registry from application settings without making network calls."""
        registry = cls()
        registry.register("fake", FakeLLMProvider())

        if settings.resolved_gemini_api_key:
            registry.register(
                "gemini",
                GeminiProvider(
                    api_key=settings.resolved_gemini_api_key,
                    default_model=settings.resolved_gemini_model,
                    default_timeout_seconds=float(settings.llm_timeout_seconds),
                    default_max_output_tokens=settings.llm_max_output_tokens,
                    simulator_mode=settings.simulator_mode,
                ),
            )

        if settings.resolved_groq_api_key:
            registry.register(
                "groq",
                GroqProvider(
                    api_key=settings.resolved_groq_api_key,
                    default_model=settings.groq_model,
                    default_timeout_seconds=float(settings.llm_timeout_seconds),
                    default_max_output_tokens=settings.llm_max_output_tokens,
                    simulator_mode=settings.simulator_mode,
                    free_tier_verified=settings.groq_free_tier_verified,
                    verified_free_models=settings.groq_verified_free_model_list,
                ),
            )

        return registry
