"""LLM provider abstractions and factory."""

from aims.llm.base import LLMError, LLMProvider, Refusal
from aims.llm.cli_provider import (
    CLI_TOOLS,
    CLIProvider,
    CLITool,
    augmented_search_path,
    detect_cli_tools,
    resolve_cli_binary,
)
from aims.llm.factory import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_OPENAI_MODEL,
    ProviderInfo,
    create_provider,
    detect_provider_info,
)
from aims.llm.mock import MockLLMProvider

__all__ = [
    "CLI_TOOLS",
    "CLIProvider",
    "CLITool",
    "DEFAULT_ANTHROPIC_MODEL",
    "DEFAULT_OPENAI_MODEL",
    "LLMError",
    "LLMProvider",
    "MockLLMProvider",
    "ProviderInfo",
    "Refusal",
    "augmented_search_path",
    "create_provider",
    "detect_cli_tools",
    "detect_provider_info",
    "resolve_cli_binary",
]
