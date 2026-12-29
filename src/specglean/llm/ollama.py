"""Local models through Ollama."""

from typing import Any

import httpx2

from specglean.llm.base import LLMError
from specglean.llm.http import JsonApi


class OllamaProvider:
    def __init__(
        self,
        model: str,
        *,
        base_url: str = "http://127.0.0.1:11434",
        context: int = 8192,
        max_calls: int = 200,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._model = model
        self._context = context
        # The first call loads the model into memory, which can take a while.
        self._client = httpx2.AsyncClient(base_url=base_url, timeout=180, transport=transport)
        self._api = JsonApi(self._client, name=self.name, max_calls=max_calls, attempts=2)

    @property
    def name(self) -> str:
        return f"ollama/{self._model}"

    async def close(self) -> None:
        await self._client.aclose()

    async def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> str:
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "think": False,
            "format": schema,
            "options": {
                "temperature": 0,
                "seed": 0,
                "num_ctx": self._context,
                "num_predict": 1500,
            },
        }
        answer = await self._api.post("/api/chat", body)
        try:
            return str(answer["message"]["content"])
        except (KeyError, TypeError) as error:
            raise LLMError(f"{self.name}: unexpected answer") from error
