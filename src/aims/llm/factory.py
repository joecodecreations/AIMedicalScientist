"""Factory and auto-detection for LLM providers."""

from __future__ import annotations

from typing import NamedTuple

from aims.config import Settings
from aims.llm.anthropic_provider import DEFAULT_ANTHROPIC_MODEL, AnthropicProvider
from aims.llm.base import LLMProvider
from aims.llm.cli_provider import CLI_TOOLS, CLIProvider
from aims.llm.mock import MockLLMProvider
from aims.llm.openai_provider import DEFAULT_OPENAI_MODEL, OpenAIProvider

VALID_PROVIDERS = frozenset({"auto", "anthropic", "openai", "mock", "none", *CLI_TOOLS.keys()})


class ProviderInfo(NamedTuple):
    """Resolved provider identifier, model display name, and human-readable label."""

    name: str
    model: str | None
    label: str


def detect_provider_info(
    settings: Settings,
    *,
    override_provider: str | None = None,
    override_model: str | None = None,
) -> ProviderInfo:
    """Resolve effective (provider_name, model_name, label) without instantiating clients."""
    requested = (override_provider or settings.provider or "auto").strip().lower()
    if requested not in VALID_PROVIDERS:
        raise ValueError(
            f"Unknown provider '{requested}'. Choose from: {', '.join(sorted(VALID_PROVIDERS))}."
        )

    effective_model = (override_model or settings.model or "").strip() or None

    if requested == "none":
        return ProviderInfo("none", None, "Evidence-only")
    if requested == "mock":
        return ProviderInfo("mock", effective_model or "mock-deterministic-v2", "Mock")

    if requested == "auto":
        if settings.has_anthropic_credentials():
            return ProviderInfo(
                "anthropic",
                effective_model or DEFAULT_ANTHROPIC_MODEL,
                "Anthropic",
            )
        if settings.has_openai_credentials():
            return ProviderInfo(
                "openai",
                effective_model or DEFAULT_OPENAI_MODEL,
                "OpenAI",
            )
        return ProviderInfo("none", None, "Evidence-only")

    if requested == "anthropic":
        return ProviderInfo(
            "anthropic",
            effective_model or DEFAULT_ANTHROPIC_MODEL,
            "Anthropic",
        )
    if requested == "openai":
        return ProviderInfo(
            "openai",
            effective_model or DEFAULT_OPENAI_MODEL,
            "OpenAI",
        )

    if requested in CLI_TOOLS:
        tool = CLI_TOOLS[requested]
        return ProviderInfo(
            requested,
            effective_model or f"{tool.binary} default",
            tool.label,
        )

    return ProviderInfo("none", None, "Evidence-only")


def create_provider(
    settings: Settings,
    *,
    override_provider: str | None = None,
    override_model: str | None = None,
) -> LLMProvider | None:
    """Create the configured LLMProvider, or return None for evidence-only mode."""
    info = detect_provider_info(
        settings,
        override_provider=override_provider,
        override_model=override_model,
    )
    if info.name == "none":
        return None
    if info.name == "mock":
        return MockLLMProvider(model=info.model or "mock-deterministic-v2")
    if info.name == "anthropic":
        return AnthropicProvider(
            model=info.model or DEFAULT_ANTHROPIC_MODEL,
            effort=settings.effort,
            api_key=settings.anthropic_api_key,
            auth_token=settings.anthropic_auth_token,
        )
    if info.name == "openai":
        return OpenAIProvider(
            model=info.model or DEFAULT_OPENAI_MODEL,
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
        )
    if info.name in CLI_TOOLS:
        explicit_model = (override_model or settings.model or "").strip() or None
        return CLIProvider(
            info.name,
            model=explicit_model,
            timeout=settings.cli_timeout,
            concurrency=settings.cli_concurrency,
            effort=settings.effort,
        )
    return None
