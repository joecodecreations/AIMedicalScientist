"""LLM provider protocol and exceptions."""

from __future__ import annotations

from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class Refusal(Exception):
    """Raised when an LLM provider declines to fulfill a request."""


class LLMError(RuntimeError):
    """Raised when an LLM API call fails unexpectedly."""


@runtime_checkable
class LLMProvider(Protocol):
    """Protocol implemented by all structured-output LLM providers."""

    name: str
    model: str

    async def generate(self, *, system: str, user: str, schema: type[T]) -> T:
        """Generate a structured Pydantic instance from system and user prompts."""
        ...
