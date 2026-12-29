"""Runs one capture from start to finish."""

import asyncio
import contextlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from importlib.metadata import version

from playwright.async_api import BrowserContext, Page
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from specglean.capture.browser import Capture, open_context
from specglean.capture.events import (
    Event,
    ExchangeRecorded,
    PageFailed,
    PageVisited,
    RequestBlocked,
)
from specglean.capture.redact import Redactor
from specglean.policy import Budget, Limits, Policy, Robots, Scope, fetch_robots
from specglean.store import Store

ROBOTS_AGENT = "specglean"
SETTLE_SECONDS = 15.0
_REFUSALS = frozenset({401, 403, 407, 429, 503})


class StopReason(StrEnum):
    COMPLETED = "completed"
    REFUSED = "refused"
    """The site declined to serve us. Retrying or disguising the browser is not an option."""
    MAX_SECONDS = "max_seconds"
    MAX_REQUESTS = "max_requests"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class CaptureOptions:
    urls: Sequence[str]
    allow_hosts: Sequence[str] = ()
    limits: Limits = field(default_factory=Limits)
    keep_values: bool = False
    headed: bool = False
    """Show the browser and let the user drive after the first page, under the same policy."""


@dataclass(frozen=True, slots=True)
class CaptureResult:
    session_id: int
    stop_reason: StopReason


async def run_capture(
    options: CaptureOptions, store: Store, notify: Callable[[Event], None] = lambda _: None
) -> CaptureResult:
    scope = Scope.for_session(options.urls, options.allow_hosts)
    agent = f"{ROBOTS_AGENT}/{version('specglean')}"

    async def fetch(url: str) -> str:
        return await fetch_robots(url, user_agent=agent, in_scope=scope.allows)

    policy = Policy(scope, Robots(fetch, ROBOTS_AGENT), Budget(options.limits))
    redactor = Redactor(keep_values=options.keep_values)
    session_id = store.start_session([redactor.location(url) for url in options.urls])

    def emit(event: Event) -> None:
        if isinstance(event, ExchangeRecorded):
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
            visit = _Visit(context, capture, policy, redactor, emit)
            stop = await visit.run(options)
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

    async def run(self, options: CaptureOptions) -> StopReason:
        try:
            async with asyncio.timeout(options.limits.max_seconds):
                page = await self.context.new_page()
                for url in options.urls:
                    if stop := await self._open(page, url):
                        return stop
                if options.headed:
                    return await self._hand_over(page)
        except TimeoutError:
            return StopReason.MAX_SECONDS
        return self._limit() or StopReason.COMPLETED

    def _limit(self) -> StopReason | None:
        if self.capture.throttled.is_set():
            return StopReason.REFUSED
        exhausted = self.policy.budget.exhausted()
        return StopReason(exhausted) if exhausted else None

    async def _open(self, page: Page, url: str) -> StopReason | None:
        location = self.redactor.location(url)
        try:
            response = await page.goto(url, wait_until="load")
        except PlaywrightError as error:
            self.emit(PageFailed(location, _summary(error)))
            return self._limit()
        status = response.status if response else None
        self.emit(PageVisited(location, status))
        if status in _REFUSALS:
            return StopReason.REFUSED
        with contextlib.suppress(PlaywrightTimeoutError):
            await page.wait_for_load_state("networkidle", timeout=SETTLE_SECONDS * 1000)
        await self.capture.drain()
        return self._limit()

    async def _hand_over(self, page: Page) -> StopReason:
        while not page.is_closed():
            if stop := self._limit():
                return stop
            await asyncio.sleep(0.25)
        return StopReason.COMPLETED


def _summary(error: PlaywrightError) -> str:
    """The network error code only: the full message repeats the URL, query included."""
    if isinstance(error, PlaywrightTimeoutError):
        return "timeout"
    _, found, rest = error.message.partition("net::")
    return rest.split()[0] if found else "navigation failed"
