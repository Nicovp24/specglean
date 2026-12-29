"""Replay answers saved from a real model, for tests and for a demo without network."""

import hashlib
import json
from pathlib import Path
from typing import Any

from specglean.llm.base import LLMError, LLMProvider


def _key(system: str, prompt: str, schema: dict[str, Any]) -> str:
    text = json.dumps([system, prompt, schema], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


class RecordedProvider:
    def __init__(self, path: Path) -> None:
        self._answers: dict[str, str] = {}
        self._source = "nothing"
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
            for entry in map(json.loads, filter(None, lines)):
                self._answers[entry["key"]] = entry["answer"]
                self._source = entry["provider"]
        except (OSError, ValueError, KeyError) as error:
            raise LLMError(f"cannot read the recording {path}") from error

    @property
    def name(self) -> str:
        return f"recorded/{self._source}"

    async def close(self) -> None:
        pass

    async def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> str:
        try:
            return self._answers[_key(system, prompt, schema)]
        except KeyError:
            raise LLMError("this question is not in the recording") from None


class RecordingProvider:
    """Pass everything to another provider and append its answers to a file."""

    def __init__(self, inner: LLMProvider, path: Path) -> None:
        self._inner = inner
        self._path = path

    @property
    def name(self) -> str:
        return self._inner.name

    async def close(self) -> None:
        await self._inner.close()

    async def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> str:
        answer = await self._inner.complete(system, prompt, schema)
        entry = {
            "key": _key(system, prompt, schema),
            "provider": self._inner.name,
            "answer": answer,
        }
        with self._path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(entry) + "\n")
        return answer
