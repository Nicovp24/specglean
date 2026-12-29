import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel

from specglean.llm import LLMError, ProviderName, ask, create_provider
from specglean.llm.gemini import GeminiProvider
from specglean.llm.http import JsonApi
from specglean.llm.ollama import OllamaProvider
from specglean.llm.recorded import RecordedProvider, RecordingProvider


class Answer(BaseModel):
    value: int


class Script:
    """A provider that says what it is told to."""

    name = "script"

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    async def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> str:
        self.prompts.append(prompt)
        return self.answers.pop(0)

    async def close(self) -> None: ...


async def test_invalid_answers_get_one_correction() -> None:
    provider = Script('{"value": "x"}', '{"value": 3}')
    assert (await ask(provider, "s", "p", Answer)).value == 3
    assert "previous answer was invalid" in provider.prompts[1]
    with pytest.raises(LLMError, match="twice"):
        await ask(Script("no", "no"), "s", "p", Answer)


class Server:
    def __init__(self, *responses: httpx2.Response) -> None:
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []
        self.waits: list[float] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.responses.pop(0)

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)

    def api(self, **options: Any) -> JsonApi:
        client = httpx2.AsyncClient(
            base_url="https://llm.test", transport=httpx2.MockTransport(self)
        )
        return JsonApi(client, name="test", sleep=self.sleep, **options)


async def test_retries_honour_the_requested_wait() -> None:
    info = {"error": {"details": [{"retryDelay": "17s"}]}}
    server = Server(
        httpx2.Response(503, headers={"retry-after": "9"}),
        httpx2.Response(429, json=info),
        httpx2.Response(200, json={"ok": True}),
    )
    assert await server.api().post("/", {}) == {"ok": True}
    assert server.waits == [9, 17]


@pytest.mark.parametrize(
    ("responses", "options", "calls", "message"),
    [
        ([400], {}, 1, "status 400"),
        ([500, 500, 500], {}, 3, "status 500"),
        ([500, 500], {"max_calls": 2}, 2, "call limit"),
    ],
)
async def test_gives_up(
    responses: list[int], options: dict[str, int], calls: int, message: str
) -> None:
    server = Server(*map(httpx2.Response, responses))
    with pytest.raises(LLMError, match=message):
        await server.api(**options).post("/", {})
    assert len(server.requests) == calls


async def test_an_exhausted_daily_quota_is_not_retried() -> None:
    server = Server(httpx2.Response(429, text="GenerateRequestsPerDayPerProject-FreeTier"))
    api = server.api()
    for _ in range(2):
        with pytest.raises(LLMError):
            await api.post("/", {})
    assert len(server.requests) == 1


async def test_gemini_request_and_answer() -> None:
    steps = [
        {"type": "thought", "summary": []},
        {"type": "model_output", "content": [{"type": "text", "text": '{"value": 1}'}]},
    ]
    server = Server(httpx2.Response(200, json={"steps": steps}))
    provider = GeminiProvider("k3y", "gemini-3.8-flash", transport=httpx2.MockTransport(server))
    assert (await ask(provider, "system", "prompt", Answer)).value == 1
    request = server.requests[0]
    body = json.loads(request.content)
    assert request.headers["x-goog-api-key"] == "k3y"
    assert "k3y" not in str(request.url) + request.content.decode()
    assert body["store"] is False
    assert body["response_format"]["schema"]["required"] == ["value"]


async def test_ollama_request_and_answer() -> None:
    server = Server(httpx2.Response(200, json={"message": {"content": '{"value": 2}'}}))
    provider = OllamaProvider("qwen3.5:9b", transport=httpx2.MockTransport(server))
    assert (await ask(provider, "system", "prompt", Answer)).value == 2
    body = json.loads(server.requests[0].content)
    assert (body["think"], body["stream"]) == (False, False)
    assert body["format"]["required"] == ["value"]


async def test_recordings_replay_exactly_what_was_asked(tmp_path: Path) -> None:
    path = tmp_path / "answers.jsonl"
    await RecordingProvider(Script('{"value": 5}'), path).complete("s", "p", {})
    replay = RecordedProvider(path)
    assert replay.name == "recorded/script"
    assert await replay.complete("s", "p", {}) == '{"value": 5}'
    with pytest.raises(LLMError, match="not in the recording"):
        await replay.complete("s", "other", {})


def test_provider_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        create_provider(ProviderName.GEMINI)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=x\nSPECGLEAN_GEMINI_MODEL=other\n")
    assert create_provider(ProviderName.GEMINI).name == "gemini/other"
    assert create_provider(ProviderName.GEMINI, model="third").name == "gemini/third"
