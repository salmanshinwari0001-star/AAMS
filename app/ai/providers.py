"""Provider abstraction for the Adeeb AI Assistant (Phase 5, Task 10).

Every model backend implements :class:`AIProviderInterface` so the rest of the
application never depends on a concrete vendor. The local Ollama provider is
the default and the only provider allowed without explicit privacy approval.
External providers (OpenAI-compatible endpoints and Hugging Face) require
``AISettings.external_provider_approved`` to be set deliberately by the
operator; until then the AI assistant stays offline and no student data can be
uploaded anywhere.

The core AAMS desktop application never imports this module for normal
student, fee, attendance or finance operations, so an unavailable provider can
never block core functionality.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.ai import model_config as mc


class AgentConfigError(RuntimeError):
    """Raised when the LLM provider or smolagents runtime cannot be initialized."""


def _smolagents_available() -> tuple[bool, str]:
    try:
        import smolagents  # noqa: F401
    except ImportError:
        return False, "smolagents is not installed. Run: python requirements.py --ai"
    return True, ""


class AIProviderInterface(ABC):
    """Common contract for every AI model provider."""

    provider_id: str = ""
    display_name: str = ""
    is_external: bool = False
    requires_api_key: bool = False

    def is_configured(self, settings: mc.AISettings) -> tuple[bool, str]:
        """Return ``(configured, human_readable_reason)`` without any network call."""
        raise NotImplementedError

    def test_connection(self, settings: mc.AISettings, *, timeout: float = 4.0) -> dict[str, Any]:
        """Return a status dict ``{available, provider, models, message}``."""
        raise NotImplementedError

    @abstractmethod
    def build_model(self, settings: mc.AISettings) -> tuple[Any, tuple[str, ...]]:
        """Return ``(smolagents_model, secret_values_to_redact)``."""
        raise NotImplementedError

    def status(self, settings: mc.AISettings | None = None, *, test: bool = False) -> dict[str, Any]:
        """Return a non-network status dict (or run ``test_connection`` when ``test``)."""
        cfg = settings or mc.load_ai_settings()
        base = self.describe(cfg)
        if test:
            base["test"] = self.test_connection(cfg)
        return base

    def describe(self, settings: mc.AISettings) -> dict[str, Any]:
        configured, reason = self.is_configured(settings)
        return {
            "provider": self.provider_id,
            "display_name": self.display_name,
            "external": self.is_external,
            "configured": configured,
            "reason": reason,
            "model_id": settings.model_id,
            "privacy_approval_required": bool(self.is_external and not settings.external_provider_approved),
        }


class DisabledProvider(AIProviderInterface):
    provider_id = "none"
    display_name = "Disabled (offline only)"

    def is_configured(self, settings: mc.AISettings) -> tuple[bool, str]:
        return False, "No AI model provider is selected."

    def test_connection(self, settings: mc.AISettings, *, timeout: float = 4.0) -> dict[str, Any]:
        return {
            "available": False,
            "provider": "none",
            "models": [],
            "message": "No AI model provider selected. Core AAMS features continue to work offline.",
        }

    def build_model(self, settings: mc.AISettings) -> tuple[Any, tuple[str, ...]]:
        raise AgentConfigError(
            "No AI model provider is selected. Choose Ollama or a remote provider in AI Settings."
        )


class LocalAIProvider(AIProviderInterface):
    """Local Ollama server reached strictly over loopback."""

    provider_id = "ollama"
    display_name = "Ollama (local)"
    is_external = False

    def is_configured(self, settings: mc.AISettings) -> tuple[bool, str]:
        if not settings.model_id:
            return False, "Enter an installed Ollama model ID in AI Settings."
        return True, "Local Ollama provider configured."

    def test_connection(self, settings: mc.AISettings, *, timeout: float = 4.0) -> dict[str, Any]:
        return mc.check_model_availability(settings, timeout=timeout)

    def build_model(self, settings: mc.AISettings) -> tuple[Any, tuple[str, ...]]:
        ok, reason = self.is_configured(settings)
        if not ok:
            raise AgentConfigError(reason)
        ok_pkg, pkg_reason = _smolagents_available()
        if not ok_pkg:
            raise AgentConfigError(pkg_reason)
        from smolagents import OpenAIServerModel

        api_base = f"{settings.ollama_host}/v1"
        try:
            model = OpenAIServerModel(
                model_id=settings.model_id,
                api_base=api_base,
                api_key="ollama",
                temperature=settings.temperature,
                max_tokens=settings.max_tokens,
                client_kwargs={"timeout": settings.timeout_seconds},
            )
        except ModuleNotFoundError as exc:
            raise AgentConfigError(
                "Missing 'openai' dependency for Ollama/OpenAI-compatible models. "
                "Run: python requirements.py --ai"
            ) from exc
        return model, ()


class RemoteOpenAICompatibleProvider(AIProviderInterface):
    """Any OpenAI-compatible HTTPS endpoint, explicitly approved by the operator."""

    provider_id = "openai_compatible"
    display_name = "External OpenAI-compatible endpoint"
    is_external = True
    requires_api_key = True

    def is_configured(self, settings: mc.AISettings) -> tuple[bool, str]:
        if not settings.remote_api_base or not settings.model_id:
            return False, "Set both Remote API endpoint and Model ID in AI Settings."
        api_key = mc.get_api_key(settings)
        if not api_key:
            return (
                False,
                (
                    f"API key is missing for provider '{settings.provider}'. "
                    "Configure it in AI Settings or set the environment variable."
                ),
            )
        if not settings.external_provider_approved:
            return (
                False,
                (
                    "External AI provider requires explicit privacy approval in AI Settings "
                    "before any data is sent. Local Ollama works fully offline."
                ),
            )
        return True, "External endpoint configured and approved."

    def test_connection(self, settings: mc.AISettings, *, timeout: float = 4.0) -> dict[str, Any]:
        if not settings.external_provider_approved:
            return {
                "available": False,
                "provider": self.provider_id,
                "models": [],
                "message": (
                    "External AI provider is not approved for data sharing. "
                    "Enable privacy approval in AI Settings or use local Ollama."
                ),
            }
        return mc.check_model_availability(settings, timeout=timeout)

    def build_model(self, settings: mc.AISettings) -> tuple[Any, tuple[str, ...]]:
        api_key = mc.get_api_key(settings)
        if not api_key:
            raise AgentConfigError(
                f"API key is missing for provider '{settings.provider}'. "
                "Configure it in AI Settings or set the environment variable."
            )
        if not settings.external_provider_approved:
            raise AgentConfigError(
                "External AI provider requires explicit privacy approval in AI Settings "
                "before any data is sent. Local Ollama works fully offline."
            )
        if not settings.remote_api_base or not settings.model_id:
            raise AgentConfigError("Set both Remote API endpoint and Model ID in AI Settings.")
        ok_pkg, pkg_reason = _smolagents_available()
        if not ok_pkg:
            raise AgentConfigError(pkg_reason)
        from smolagents import OpenAIServerModel

        try:
            model = OpenAIServerModel(
                model_id=settings.model_id,
                api_base=settings.remote_api_base,
                api_key=api_key,
                temperature=settings.temperature,
                max_tokens=settings.max_tokens,
                client_kwargs={"timeout": settings.timeout_seconds},
            )
        except ModuleNotFoundError as exc:
            raise AgentConfigError(
                "Missing 'openai' dependency for OpenAI-compatible endpoints. "
                "Run: python requirements.py --ai"
            ) from exc
        return model, (api_key,)


class HuggingFaceProvider(AIProviderInterface):
    provider_id = "huggingface"
    display_name = "Hugging Face Inference"
    is_external = True
    requires_api_key = True

    def is_configured(self, settings: mc.AISettings) -> tuple[bool, str]:
        if not settings.model_id:
            return False, "Enter a Hugging Face model ID in AI Settings."
        if not mc.get_api_key(settings):
            return (
                False,
                (
                    f"API key is missing for provider '{settings.provider}'. "
                    "Configure it in AI Settings or set the environment variable."
                ),
            )
        if not settings.external_provider_approved:
            return (
                False,
                (
                    "External AI provider requires explicit privacy approval in AI Settings "
                    "before any data is sent. Local Ollama works fully offline."
                ),
            )
        return True, "Hugging Face provider configured and approved."

    def test_connection(self, settings: mc.AISettings, *, timeout: float = 4.0) -> dict[str, Any]:
        if not settings.external_provider_approved:
            return {
                "available": False,
                "provider": self.provider_id,
                "models": [],
                "message": (
                    "External AI provider is not approved for data sharing. "
                    "Enable privacy approval in AI Settings or use local Ollama."
                ),
            }
        return mc.check_model_availability(settings, timeout=timeout)

    def build_model(self, settings: mc.AISettings) -> tuple[Any, tuple[str, ...]]:
        if not settings.model_id:
            raise AgentConfigError("Enter a Hugging Face model ID in AI Settings.")
        api_key = mc.get_api_key(settings)
        if not api_key:
            raise AgentConfigError(
                f"API key is missing for provider '{settings.provider}'. "
                "Configure it in AI Settings or set the environment variable."
            )
        if not settings.external_provider_approved:
            raise AgentConfigError(
                "External AI provider requires explicit privacy approval in AI Settings "
                "before any data is sent. Local Ollama works fully offline."
            )
        ok_pkg, pkg_reason = _smolagents_available()
        if not ok_pkg:
            raise AgentConfigError(pkg_reason)
        from smolagents import InferenceClientModel

        model = InferenceClientModel(
            model_id=settings.model_id,
            token=api_key,
            temperature=settings.temperature,
            max_tokens=settings.max_tokens,
            timeout=settings.timeout_seconds,
        )
        return model, (api_key,)


PROVIDER_REGISTRY: dict[str, AIProviderInterface] = {
    "none": DisabledProvider(),
    "ollama": LocalAIProvider(),
    "openai_compatible": RemoteOpenAICompatibleProvider(),
    "huggingface": HuggingFaceProvider(),
}


def get_provider(provider_id: str) -> AIProviderInterface:
    provider = PROVIDER_REGISTRY.get((provider_id or "").strip())
    if provider is None:
        raise AgentConfigError(f"Unsupported AI provider: {provider_id}")
    return provider


def build_model(settings: mc.AISettings | None = None) -> tuple[Any, tuple[str, ...]]:
    """Construct a smolagents model through the configured provider adapter."""
    cfg = settings or mc.load_ai_settings()
    provider = get_provider(cfg.provider)
    return provider.build_model(cfg)


def provider_status(settings: mc.AISettings | None = None, *, test: bool = False) -> dict[str, Any]:
    """Return provider configuration + optional connection test status."""
    cfg = settings or mc.load_ai_settings()
    provider = get_provider(cfg.provider)
    info = provider.describe(cfg)
    if test:
        info["connection"] = provider.test_connection(cfg)
    else:
        info["connection"] = None
    return info


def test_provider_connection(settings: mc.AISettings | None = None) -> dict[str, Any]:
    """Run a safe connection test for the configured provider."""
    cfg = settings or mc.load_ai_settings()
    return get_provider(cfg.provider).test_connection(cfg)
