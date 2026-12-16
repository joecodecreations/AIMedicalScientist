"""OpenAI and OpenAI-compatible structured-output provider."""

from __future__ import annotations

import json
from typing import Any, TypeVar

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from aims.llm.base import LLMError, Refusal

T = TypeVar("T", bound=BaseModel)

DEFAULT_OPENAI_MODEL = "gpt-5"


class OpenAIProvider:
    """Async structured-output provider backed by `openai.AsyncOpenAI`."""

    name = "openai"

    def __init__(
        self,
        *,
        model: str = DEFAULT_OPENAI_MODEL,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> None:
        self.model = model
        self.base_url = (base_url or "").strip() or None
        client_kwargs: dict[str, Any] = {}
        if api_key:
            client_kwargs["api_key"] = api_key
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        self._client = AsyncOpenAI(**client_kwargs)

    async def _generate_json_fallback(self, *, system: str, user: str, schema: type[T]) -> T:
        schema_json = json.dumps(schema.model_json_schema(), indent=2)
        augmented_system = (
            f"{system}\n\n"
            "Return ONLY valid JSON matching this JSON Schema (no markdown fences, no commentary):\n"
            f"{schema_json}"
        )
        try:
            resp = await self._client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": augmented_system},
                    {"role": "user", "content": user},
                ],
                response_format={"type": "json_object"},
            )
        except openai.RateLimitError as exc:
            raise LLMError(f"OpenAI-compatible rate limit exceeded: {exc}") from exc
        except openai.APIStatusError as exc:
            raise LLMError(f"OpenAI-compatible API error ({exc.status_code}): {exc}") from exc
        except openai.APIConnectionError as exc:
            raise LLMError(f"OpenAI-compatible connection error: {exc}") from exc

        message = resp.choices[0].message
        if getattr(message, "refusal", None):
            raise Refusal(str(message.refusal))
        raw_content = message.content or ""
        try:
            return schema.model_validate_json(raw_content)
        except ValidationError as exc:
            raise LLMError(f"Failed to validate JSON fallback output: {exc}") from exc

    async def generate(self, *, system: str, user: str, schema: type[T]) -> T:
        """Call OpenAI `chat.completions.parse`, falling back to JSON mode for custom endpoints."""
        try:
            resp = await self._client.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format=schema,
            )
        except (openai.BadRequestError, openai.UnprocessableEntityError, AttributeError, TypeError):
            if self.base_url:
                return await self._generate_json_fallback(system=system, user=user, schema=schema)
            raise
        except openai.RateLimitError as exc:
            raise LLMError(f"OpenAI rate limit exceeded: {exc}") from exc
        except openai.APIStatusError as exc:
            if self.base_url and exc.status_code in {400, 404, 422, 501}:
                return await self._generate_json_fallback(system=system, user=user, schema=schema)
            raise LLMError(f"OpenAI API error ({exc.status_code}): {exc}") from exc
        except openai.APIConnectionError as exc:
            raise LLMError(f"OpenAI connection error: {exc}") from exc

        message = resp.choices[0].message
        if getattr(message, "refusal", None):
            raise Refusal(str(message.refusal))
        parsed = getattr(message, "parsed", None)
        if parsed is None:
            if self.base_url:
                return await self._generate_json_fallback(system=system, user=user, schema=schema)
            raise LLMError("OpenAI response did not contain a parsed structured output.")
        return parsed
