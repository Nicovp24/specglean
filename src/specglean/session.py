"""Runs one capture from start to finish."""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from importlib.metadata import version

from playwright.async_api import BrowserContext, Page
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from specglean.capture.browser import Capture, open_context
from specglean.capture.events import (
    ActionChosen,
    Event,
    ExchangeRecorded,
    PageFailed,
    PageVisited,
    RequestBlocked,
)
from specglean.capture.model import Exchange
from specglean.capture.redact import Redactor
from specglean.explore import (
    Action,
    Kind,
    Memory,
    Observation,
    Strategy,
    perform,
    read_actions,
)
from specglean.infer import infer_api
from specglean.policy import Budget, Limits, Policy, Robots, Scope, fetch_robots
from specglean.store import Store

ROBOTS_AGENT = "specglean"
SETTLE_SECONDS = 15.0
QUIET_SECONDS = 0.5
PARSE_SECONDS = 5.0
_THROTTLED = frozenset({429, 503})
_DENIED = frozenset({401, 403, 407})


class StopReason(StrEnum):
    COMPLETED = "completed"
    REFUSED = "refused"
    """The site declined to serve us. Retrying or disguising the browser is not an option."""
    MAX_SECONDS = "max_seconds"
    MAX_REQUESTS = "max_requests"
    MAX_STEPS = "max_steps"
    INTERRUPTED = "interrupted"


OnPage = Callable[[Page], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class CaptureOptions:
    urls: Sequence[str]
    allow_hosts: Sequence[str] = ()
    limits: Limits = field(default_factory=Limits)
    keep_values: bool = False
    headed: bool = False
    """Show the browser and let the user drive after the first page, under the same policy."""
    strategy: Strategy | None = None
    """Who chooses the actions after opening ``urls``; nobody by default."""
    max_steps: int = 40


@dataclass(frozen=True, slots=True)
class CaptureResult:
    session_id: int
    stop_reason: StopReason


async def run_capture(
    options: CaptureOptions,
    store: Store,
    notify: Callable[[Event], None] = lambda _: None,
    on_page: OnPage | None = None,
) -> CaptureResult:
    """Capture a session. ``on_page`` runs once, with the page that will be used."""
    scope = Scope.for_session(options.urls, options.allow_hosts)
    agent = f"{ROBOTS_AGENT}/{version('specglean')}"

    async def fetch(url: str) -> str:
        return await fetch_robots(url, user_agent=agent, in_scope=scope.allows)

    policy = Policy(scope, Robots(fetch, ROBOTS_AGENT), Budget(options.limits))
    redactor = Redactor(keep_values=options.keep_values)
    session_id = store.start_session([redactor.location(url) for url in options.urls])
    exchanges: list[Exchange] = []

    def emit(event: Event) -> None:
        if isinstance(event, ExchangeRecorded):
            exchanges.append(event.exchange)
            store.add_exchange(session_id, event.exchange)
        elif isinstance(event, RequestBlocked):
            store.add_blocked(session_id, event.reason, event.method, event.origin)
        notify(event)

    capture = Capture(redactor, scope.allows, emit)
    stop = StopReason.INTERRUPTED
    try:
        async with open_context(
            policy, capture, user_agent_suffix=agent, headless=not options.headed
        ) as context:
            visit = _Visit(context, capture, policy, redactor, emit, exchanges)
            stop = await visit.run(options, on_page)
            await capture.drain()
    finally:
        store.finish_session(session_id, stop)
    return CaptureResult(session_id, stop)


@dataclass(slots=True)
class _Visit:
    context: BrowserContext
    capture: Capture
    policy: Policy
    redactor: Redactor
    emit: Callable[[Event], None]
    exchanges: list[Exchange]
    memory: Memory = field(default_factory=Memory)

    async def run(self, options: CaptureOptions, on_page: OnPage | None) -> StopReason:
        try:
            async with asyncio.timeout(options.limits.max_seconds):
                page = await self.context.new_page()
                if on_page:
                    await on_page(page)
                for url in options.urls:
                    if stop := await self._open(page, url, chosen_by_user=True):
                        return stop
                if options.headed:
                    return await self._hand_over(page)
                if options.strategy:
                    return await self._explore(page, options.strategy, options.max_steps)
        except TimeoutError:
            return StopReason.MAX_SECONDS
        return self._limit() or StopReason.COMPLETED

    def _limit(self) -> StopReason | None:
        if self.capture.throttled.is_set():
            return StopReason.REFUSED
        exhausted = self.policy.budget.exhausted()
        return StopReason(exhausted) if exhausted else None

    def _route(self, url: str) -> str:
        location = self.redactor.location(url)
        _, _, path = str(location).partition("://")[2].partition("/")
        return f"/{path}"

    async def _open(
        self, page: Page, url: str, *, chosen_by_user: bool = False
    ) -> StopReason | None:
        location = self.redactor.location(url)
        self.memory.opened(url, self._route(url))
        try:
            response = await page.goto(url, wait_until="commit")
        except PlaywrightError as error:
            self.emit(PageFailed(location, _summary(error)))
            return self._limit()
        status = response.status if response else None
        self.emit(PageVisited(location, status))
        # One private page found while exploring is normal; the user's own page is not.
        if status in _THROTTLED or (chosen_by_user and status in _DENIED):
            return StopReason.REFUSED
        await self._settle(page)
        return self._limit()

    async def _settle(self, page: Page) -> None:
        with contextlib.suppress(PlaywrightError):
            await page.wait_for_load_state("domcontentloaded", timeout=PARSE_SECONDS * 1000)
        await self.capture.idle(quiet=QUIET_SECONDS, timeout=SETTLE_SECONDS)
        await self.capture.drain()

    async def _hand_over(self, page: Page) -> StopReason:
        while not page.is_closed():
            if stop := self._limit():
                return stop
            await asyncio.sleep(0.25)
        return StopReason.COMPLETED

    async def _explore(self, page: Page, strategy: Strategy, max_steps: int) -> StopReason:
        frontier: dict[str, Action] = {}
        for step in range(1, max_steps + 1):
            current = await self._read(page)
            for action in current:
                if action.kind is Kind.OPEN and action.url:
                    frontier.setdefault(action.url, action)
            controls = [action for action in current if action.kind is not Kind.OPEN]
            budget = self.policy.budget
            links = list(frontier.values()) if budget.pages < budget.limits.max_pages else []
            ranked = self.memory.rank([*controls, *links])
            if not ranked:
                return StopReason.COMPLETED
            choice = await strategy.choose(
                Observation(
                    page=self._route(page.url),
                    actions=ranked,
                    endpoints=self._known(),
                    steps_left=max_steps - step + 1,
                )
            )
            action = choice.action
            self.emit(
                ActionChosen(
                    step, action.kind, action.label, action.target, choice.chosen_by, choice.reason
                )
            )
            url = page.url
            if stop := await self._act(page, action):
                return stop
            pending = any(item is not action and item in controls for item in ranked)
            if action.kind is not Kind.OPEN and page.url != url and pending:
                self.memory.unfinished(url)
                frontier.setdefault(url, Action(Kind.OPEN, "the previous page", self._route(url), url=url))
        return StopReason.MAX_STEPS

    async def _read(self, page: Page) -> list[Action]:
        try:
            return await read_actions(
                page,
                in_scope=self.policy.scope.allows,
                route=self._route,
                redact=self.redactor.label,
            )
        except PlaywrightError:
            return []  # The page navigated while it was being read.

    def _known(self) -> list[str]:
        endpoints = infer_api(self.exchanges).endpoints
        return [f"{endpoint.method} {endpoint.template}" for endpoint in endpoints]

    async def _act(self, page: Page, action: Action) -> StopReason | None:
        if action.kind is Kind.OPEN and action.url:
            return await self._open(page, action.url)
        before = len(self.exchanges)
        with contextlib.suppress(PlaywrightError):
            await perform(page, action)
        await self._settle(page)
        for extra in self.context.pages:
            if extra is not page:
                await extra.close()
        self.memory.tried(action, found_something=len(self.exchanges) > before)
        return self._limit()


def _summary(error: PlaywrightError) -> str:
    """The network error code only: the full message repeats the URL, query included."""
    if isinstance(error, PlaywrightTimeoutError):
        return "timeout"
    _, found, rest = error.message.partition("net::")
    return rest.split()[0] if found else "navigation failed"
