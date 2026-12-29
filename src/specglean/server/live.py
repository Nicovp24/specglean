"""State of the running session and its delivery to the interface."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from pydantic import BaseModel, ConfigDict, Field

from specglean.capture.events import (
    ActionChosen,
    Event,
    ExchangeRecorded,
    PageFailed,
    PageVisited,
    RequestBlocked,
)
from specglean.capture.model import Exchange
from specglean.explore import HeuristicStrategy, ModelStrategy
from specglean.generate import render_all
from specglean.infer import Endpoint, infer_api
from specglean.llm import LLMError, LLMProvider, ProviderName, create_provider
from specglean.policy import Limits, Scope
from specglean.session import CaptureOptions, run_capture
from specglean.store import Store

MAX_LOG = 300
INFER_INTERVAL = 0.25
_VERBS = {
    "open": "Open {label}",
    "click": "Click {label}",
    "search": "Type in {label}",
    "select": "Change {label}",
    "scroll": "Scroll to the end",
}


class SessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2000)
    allow_hosts: list[str] = Field(default=[], max_length=20)
    agent: Literal["heuristic", "gemini", "ollama"] = "heuristic"
    max_steps: int = Field(default=40, ge=1, le=200)
    max_seconds: int = Field(default=300, ge=5, le=1800)
    rate: float = Field(default=2, gt=0, le=50)


class EndpointView(BaseModel):
    method: str
    origin: str
    path: list[str]
    """Segments; parameters are written as ``{name}``."""
    name: str
    query: list[str]
    fields: list[str]
    executed: bool
    samples: int


class LogEntry(BaseModel):
    kind: Literal["step", "page", "problem"]
    text: str
    detail: str = ""
    found: int = 0
    """Endpoints that were first seen after this entry and before the next one."""


class BlockedView(BaseModel):
    reason: str
    method: str
    origin: str
    count: int


class Snapshot(BaseModel):
    """Everything the interface shows. Small enough to send whole after each change."""

    status: Literal["idle", "running", "finished", "failed"] = "idle"
    url: str = ""
    agent: str = ""
    max_steps: int = 0
    requests: int = 0
    stop_reason: str = ""
    problem: str = ""
    page: str = ""
    endpoints: list[EndpointView] = []
    log: list[LogEntry] = []
    blocked: list[BlockedView] = []
    files: dict[str, str] = {}


def view_endpoint(endpoint: Endpoint) -> EndpointView:
    schema = endpoint.success or endpoint.request_body
    if schema and schema.items and not schema.properties:
        schema = schema.items
    return EndpointView(
        method=endpoint.method,
        origin=endpoint.origin,
        path=endpoint.template.removeprefix("/").split("/"),
        name=endpoint.name,
        query=[parameter.name for parameter in endpoint.query],
        fields=[item.name for item in schema.properties] if schema else [],
        executed=endpoint.executed,
        samples=endpoint.samples,
    )


@dataclass(slots=True, eq=False)
class Subscriber:
    """One open interface. A slow one skips frames and intermediate states, never blocks us."""

    changed: asyncio.Event = field(default_factory=asyncio.Event)
    state: bool = True
    frame: bytes | None = None


class LiveSession:
    """Runs at most one session at a time and tells every subscriber about it."""

    def __init__(
        self, db: Path, make_provider: Callable[[ProviderName], LLMProvider] = create_provider
    ) -> None:
        self._db = db
        self._make_provider = make_provider
        self._task: asyncio.Task[None] | None = None
        self._subscribers: set[Subscriber] = set()
        self._exchanges: list[Exchange] = []
        self._stale = False
        self._last_frame: bytes | None = None
        self.snapshot = Snapshot()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, request: SessionRequest) -> None:
        """Raise ``ScopeError`` or ``LLMError`` before anything starts if it cannot work."""
        Scope.for_session([request.url], request.allow_hosts)
        provider = (
            None
            if request.agent == "heuristic"
            else self._make_provider(ProviderName(request.agent))
        )
        self._exchanges = []
        self._last_frame = None
        self.snapshot = Snapshot(
            status="running",
            url=request.url,
            agent=request.agent,
            max_steps=request.max_steps,
            log=[LogEntry(kind="page", text="Open the first page")],
        )
        self._task = asyncio.create_task(self._run(request, provider))
        self._publish()

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self, request: SessionRequest, provider: LLMProvider | None) -> None:
        strategy = ModelStrategy(provider) if provider else HeuristicStrategy()
        options = CaptureOptions(
            urls=[request.url],
            allow_hosts=request.allow_hosts,
            limits=Limits(max_seconds=request.max_seconds, requests_per_second=request.rate),
            strategy=strategy,
            max_steps=request.max_steps,
        )
        refresher = asyncio.create_task(self._refresh())
        status: Literal["finished", "failed"] = "finished"
        reason, problem = "interrupted", ""
        try:
            with Store.open(self._db) as store:
                result = await run_capture(options, store, self._on_event, self._on_page)
                reason = result.stop_reason
        except asyncio.CancelledError:
            pass  # The user pressed stop. What was found is still worth showing.
        except PlaywrightError as error:
            status, problem = "failed", _browser_problem(error)
        except Exception as error:
            # Shown to the person at this computer; the server itself must stay up.
            status, problem = "failed", f"{type(error).__name__}: {error}"
        finally:
            refresher.cancel()
            if provider:
                await provider.close()
        if isinstance(strategy, ModelStrategy) and strategy.failures and not problem:
            count = len(strategy.failures)
            problem = f"The heuristic replaced the model {count}x: {strategy.failures[-1]}"
        self._infer()
        api = infer_api(self._exchanges)
        self.snapshot.files = render_all(api) if api.endpoints else {}
        self.snapshot.status = status
        self.snapshot.stop_reason = reason
        self.snapshot.problem = problem
        self._publish()

    async def _refresh(self) -> None:
        """Infer again after new traffic, but not once per request."""
        while True:
            await asyncio.sleep(INFER_INTERVAL)
            if self._stale:
                self._infer()
                self._publish()

    def _infer(self) -> None:
        self._stale = False
        api = infer_api(self._exchanges)
        self.snapshot.endpoints = [view_endpoint(endpoint) for endpoint in api.endpoints]
        self.snapshot.requests = len(self._exchanges)
        # Two routes can merge into one as evidence grows, so only a new maximum is a discovery.
        found = len(api.endpoints) - sum(entry.found for entry in self.snapshot.log)
        if found > 0:
            self.snapshot.log[-1].found += found

    def _on_event(self, event: Event) -> None:
        match event:
            case ExchangeRecorded(exchange):
                self._exchanges.append(exchange)
                self._stale = True
                return
            case ActionChosen(_, kind, label, target, _, reason):
                if self._stale:
                    self._infer()  # Credit the previous step with what it caused.
                text = _VERBS[kind].format(label=label.partition(" #")[0] or "the page")
                detail = reason or (target if kind == "open" else "")
                self._log(LogEntry(kind="step", text=text, detail=detail))
            case PageVisited(location, status):
                self.snapshot.page = str(location)
                if status and status >= 400:
                    self._log(
                        LogEntry(kind="problem", text=str(location), detail=f"status {status}")
                    )
            case PageFailed(location, error):
                self._log(LogEntry(kind="problem", text=str(location), detail=error))
            case RequestBlocked(reason, method, origin, _):
                self._count_blocked(reason, method, origin)
        self._publish()

    def _log(self, entry: LogEntry) -> None:
        self.snapshot.log = [*self.snapshot.log[-MAX_LOG + 1 :], entry]

    def _count_blocked(self, reason: str, method: str, origin: str) -> None:
        for row in self.snapshot.blocked:
            if (row.reason, row.method, row.origin) == (reason, method, origin):
                row.count += 1
                return
        if len(self.snapshot.blocked) < 100:
            row = BlockedView(reason=reason, method=method, origin=origin, count=1)
            self.snapshot.blocked.append(row)

    async def _on_page(self, page: Page) -> None:
        # Frames show the page as it is, personal data included. They live in memory only and
        # go to nobody but the interface on this computer.
        await page.set_viewport_size({"width": 1280, "height": 800})
        await page.screencast.start(
            on_frame=lambda frame: self._on_frame(frame["data"]),
            size={"width": 1280, "height": 800},
            quality=60,
        )

    def _on_frame(self, data: bytes) -> None:
        self._last_frame = data
        for subscriber in self._subscribers:
            subscriber.frame = data
            subscriber.changed.set()

    def _publish(self) -> None:
        for subscriber in self._subscribers:
            subscriber.state = True
            subscriber.changed.set()

    async def updates(self) -> AsyncIterator[str | bytes]:
        """Snapshots as JSON text and frames as JPEG bytes, always the most recent ones."""
        subscriber = Subscriber(frame=self._last_frame)
        self._subscribers.add(subscriber)
        try:
            while True:
                subscriber.changed.clear()
                if subscriber.state:
                    subscriber.state = False
                    yield self.snapshot.model_dump_json()
                if subscriber.frame is not None:
                    frame, subscriber.frame = subscriber.frame, None
                    yield frame
                await subscriber.changed.wait()
        finally:
            self._subscribers.discard(subscriber)


def _browser_problem(error: PlaywrightError) -> str:
    if "playwright install" in error.message:
        return "Chromium is missing. Run: uv run playwright install chromium"
    return f"The browser failed: {error.message.splitlines()[0]}"


__all__ = ["LLMError", "LiveSession", "SessionRequest", "Snapshot"]
