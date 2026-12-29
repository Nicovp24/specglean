"""HTTP with pacing and retries for model providers."""

import asyncio
import random
from typing import Any

import httpx2

from specglean.llm.base import LLMError
from specglean.policy.limits import Pacer, Sleep

RETRIABLE = frozenset({408, 429, 500, 502, 503, 504})
MAX_WAIT_SECONDS = 60.0


class JsonApi:
    """Posts JSON, waits its turn and retries temporary failures a limited number of times."""

    def __init__(
        self,
        client: httpx2.AsyncClient,
        *,
        name: str,
        requests_per_minute: float | None = None,
        max_calls: int = 100,
        attempts: int = 3,
        sleep: Sleep = asyncio.sleep,
        pacer: Pacer | None = None,
    ) -> None:
        self._client = client
        self._name = name
        self._interval = 60 / requests_per_minute if requests_per_minute else 0.0
        self._calls_left = max_calls
        self._attempts = attempts
        self._sleep = sleep
        self._pacer = pacer or Pacer(sleep=sleep)
        self._exhausted = False

    async def post(self, path: str, body: dict[str, Any]) -> Any:
        problem = "no attempt was made"
        for attempt in range(self._attempts):
            if self._exhausted or self._calls_left <= 0:
                raise LLMError(f"{self._name}: call limit reached")
            self._calls_left -= 1
            await self._pacer.wait(self._interval, float("inf"))
            wait = 2.0**attempt + random.random()  # noqa: S311 - jitter, not a secret
            try:
                response = await self._client.post(path, json=body)
            except httpx2.HTTPError as error:
                # The message may contain the URL; the type is enough.
                problem = type(error).__name__
            else:
                if response.is_success:
                    return self._decode(response)
                problem = f"status {response.status_code}"
                if response.status_code not in RETRIABLE:
                    break
                if response.status_code == 429 and "perday" in response.text.lower():
                    self._exhausted = True
                    raise LLMError(f"{self._name}: daily quota exhausted")
                wait = max(wait, _requested_wait(response))
            if attempt + 1 < self._attempts:
                if wait > MAX_WAIT_SECONDS:
                    break
                await self._sleep(wait)
        raise LLMError(f"{self._name}: {problem}")

    def _decode(self, response: httpx2.Response) -> Any:
        try:
            return response.json()
        except ValueError as error:
            raise LLMError(f"{self._name}: the answer is not JSON") from error


def _requested_wait(response: httpx2.Response) -> float:
    """Seconds asked for by ``Retry-After`` or by Google's ``RetryInfo``."""
    header = response.headers.get("retry-after", "")
    if header.isdigit():
        return float(header)
    try:
        details = response.json()["error"]["details"]
        delays = [str(item["retryDelay"]) for item in details if "retryDelay" in item]
        return max((float(delay.removesuffix("s")) for delay in delays), default=0.0)
    except (ValueError, KeyError, TypeError):
        return 0.0
