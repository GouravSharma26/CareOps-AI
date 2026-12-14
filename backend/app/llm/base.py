"""Abstract base interface for LLM provider adapters."""

from abc import ABC, abstractmethod
from typing import Any

from app.infrastructure.config import ProviderName
from app.llm.schemas import LLMRequest, LLMResponse


class LLMProvider(ABC):
    """Common typed contract implemented by all LLM providers."""

    name: ProviderName
    default_model: str
    supports_structured_output: bool = True
    supports_function_calling: bool = True

    @abstractmethod
    def generate(self, request: LLMRequest) -> LLMResponse:
        """Execute a single model request and return a normalized response."""

    def check_capabilities(self) -> dict[str, Any]:
        """Return non-secret provider capability metadata."""
        return {
            "provider": self.name,
            "default_model": self.default_model,
            "supports_structured_output": self.supports_structured_output,
            "supports_function_calling": self.supports_function_calling,
        }
