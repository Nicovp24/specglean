"""What the rest of the code knows about language models."""

import json
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError


class LLMError(RuntimeError):
    """The model cannot help right now. Callers fall back to deterministic behaviour."""


class LLMProvider(Protocol):
    @property
    def name(self) -> str:
        """Provider and model, for reports."""

    async def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> str:
        """Return JSON text that should follow ``schema``, or raise ``LLMError``."""

    async def close(self) -> None: ...


async def ask[Answer: BaseModel](
    provider: LLMProvider, system: str, prompt: str, answer: type[Answer]
) -> Answer:
    """Ask for a validated answer. An invalid one gets a single chance to be corrected."""
    schema = answer.model_json_schema()
    text = await provider.complete(system, prompt, schema)
    try:
        return answer.model_validate_json(text)
    except ValidationError as error:
        problems = json.dumps(error.errors(include_url=False, include_input=False), default=str)
    text = await provider.complete(
        system, f"{prompt}\n\nYour previous answer was invalid: {problems[:600]}", schema
    )
    try:
        return answer.model_validate_json(text)
    except ValidationError as error:
        raise LLMError(f"{provider.name} returned an invalid answer twice") from error
