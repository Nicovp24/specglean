"""Model providers and how to choose one."""

import os
from enum import StrEnum
from pathlib import Path

from dotenv import dotenv_values

from specglean.llm.base import LLMError, LLMProvider, ask
from specglean.llm.gemini import GeminiProvider
from specglean.llm.ollama import OllamaProvider
from specglean.llm.recorded import RecordedProvider, RecordingProvider

DEFAULT_MODELS = {"gemini": "gemini-3.8-flash", "ollama": "qwen3.5:9b"}


class ProviderName(StrEnum):
    GEMINI = "gemini"
    OLLAMA = "ollama"
    RECORDED = "recorded"


def create_provider(
    name: ProviderName, *, model: str | None = None, recording: Path | None = None
) -> LLMProvider:
    """Read settings from the environment, then from ``.env``. Raise ``LLMError`` if unusable."""
    settings = {**dotenv_values(".env"), **os.environ}

    def number(key: str, default: float) -> float:
        try:
            return float(settings.get(key) or default)
        except ValueError:
            raise LLMError(f"{key} must be a number") from None

    if name is ProviderName.RECORDED:
        if recording is None:
            raise LLMError("the recorded provider needs a recording file")
        return RecordedProvider(recording)
    chosen = model or settings.get(f"SPECGLEAN_{name.upper()}_MODEL") or DEFAULT_MODELS[name]
    provider: LLMProvider
    if name is ProviderName.GEMINI:
        api_key = settings.get("GEMINI_API_KEY")
        if not api_key:
            raise LLMError("set GEMINI_API_KEY in the environment or in .env")
        provider = GeminiProvider(
            api_key,
            chosen,
            requests_per_minute=number("SPECGLEAN_GEMINI_RPM", 5),
            max_calls=int(number("SPECGLEAN_GEMINI_MAX_CALLS", 100)),
        )
    else:
        base_url = settings.get("SPECGLEAN_OLLAMA_URL") or "http://127.0.0.1:11434"
        # 4096 keeps the default model inside 8 GB of video memory. Larger ones spill into RAM.
        context = int(number("SPECGLEAN_OLLAMA_CONTEXT", 4096))
        provider = OllamaProvider(chosen, base_url=base_url, context=context)
    return RecordingProvider(provider, recording) if recording else provider


__all__ = ["LLMError", "LLMProvider", "ProviderName", "ask", "create_provider"]
