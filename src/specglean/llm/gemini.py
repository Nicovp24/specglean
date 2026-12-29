"""Gemini through the Interactions API."""

from typing import Any

import httpx2

from specglean.llm.base import LLMError
from specglean.llm.http import JsonApi

BASE_URL = "https://generativelanguage.googleapis.com/v1beta/"
API_REVISION = "2026-05-20"


class GeminiProvider:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        requests_per_minute: float = 5,
        max_calls: int = 100,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._model = model
        self._client = httpx2.AsyncClient(
            base_url=BASE_URL,
            headers={"x-goog-api-key": api_key, "Api-Revision": API_REVISION},
            timeout=60,
            transport=transport,
        )
        self._api = JsonApi(
            self._client,
            name=self.name,
            requests_per_minute=requests_per_minute,
            max_calls=max_calls,
        )

    @property
    def name(self) -> str:
        return f"gemini/{self._model}"

    async def close(self) -> None:
        await self._client.aclose()

    async def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> str:
        body = {
            "model": self._model,
            "system_instruction": system,
            "input": prompt,
            # Interactions are kept on Google's side unless told otherwise.
            "store": False,
            "generation_config": {"thinking_level": "low"},
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
        }
        answer = await self._api.post("interactions", body)
        try:
            texts = [
                content["text"]
                for step in answer["steps"]
                if step["type"] == "model_output"
                for content in step["content"]
                if content["type"] == "text"
            ]
        except (KeyError, TypeError) as error:
            raise LLMError(f"{self.name}: unexpected answer") from error
        if not texts:
            raise LLMError(f"{self.name}: empty answer")
        return "".join(texts)
