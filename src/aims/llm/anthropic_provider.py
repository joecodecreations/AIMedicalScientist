"""Anthropic Claude structured-output provider using the official SDK."""

from __future__ import annotations

from typing import Any, TypeVar

import anthropic
from anthropic import AsyncAnthropic
from pydantic import BaseModel

from aims.llm.base import LLMError, Refusal

T = TypeVar("T", bound=BaseModel)

DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "medium"


class AnthropicProvider:
    """Async structured-output provider backed by `anthropic.AsyncAnthropic`."""

    name = "anthropic"

    def __init__(
        self,
        *,
        model: str = DEFAULT_ANTHROPIC_MODEL,
        effort: str = DEFAULT_EFFORT,
        api_key: str | None = None,
        auth_token: str | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        client_kwargs: dict[str, Any] = {}
        if api_key:
            client_kwargs["api_key"] = api_key
        if auth_token:
            client_kwargs["auth_token"] = auth_token
        self._client = AsyncAnthropic(**client_kwargs)

    async def generate(self, *, system: str, user: str, schema: type[T]) -> T:
        """Call Anthropic `messages.parse` without deprecated sampling parameters."""
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 16000,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_format": schema,
            "output_config": {"effort": self.effort},
        }
        try:
            try:
                resp = await self._client.messages.parse(**kwargs)
            except TypeError:
                kwargs.pop("output_config", None)
                resp = await self._client.messages.parse(**kwargs)
        except anthropic.RateLimitError as exc:
            raise LLMError(f"Anthropic rate limit exceeded: {exc}") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Anthropic API error ({exc.status_code}): {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"Anthropic connection error: {exc}") from exc

        if getattr(resp, "stop_reason", None) == "refusal":
            raise Refusal("Anthropic model declined to generate content for this section.")

        parsed = getattr(resp, "parsed_output", None)
        if parsed is None:
            raise LLMError("Anthropic response did not contain a parsed structured output.")
        return parsed
