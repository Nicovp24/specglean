"""Playwright glue: every request goes through the policy, every response through the redactor.

``Gate`` pauses requests with the CDP ``Fetch`` domain on the browser target. Playwright's own
``context.route`` is not enough: it runs once per request and lets the browser follow redirects
by itself. A ``Fetch`` session per page is not enough either: it misses workers, and popups can
send their first request before it attaches.

``Fetch`` does not cover WebSockets, so launch flags send those to a dead proxy. The resolver
rules in the same flags are a second barrier that does not depend on this code running.
"""

import asyncio
import contextlib
import re
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import (
    BrowserContext,
    CDPSession,
    WebSocketRoute,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Request as BrowserRequest

from specglean.capture.events import Event, ExchangeRecorded, RequestBlocked
from specglean.capture.model import Exchange, Location
from specglean.capture.redact import Redactor, custom_header_names, is_json, media_type_of
from specglean.policy import SAFE_METHODS, Policy, Reason, Request

API_TYPES = frozenset({"xhr", "fetch", "ping"})
ENDLESS_TYPES = frozenset({"eventsource", "media", "websocket"})
MAX_BODY_BYTES = 5 * 1024 * 1024


class _Tasks:
    """Background work whose failures surface instead of vanishing."""

    def __init__(self) -> None:
        self._running: set[asyncio.Task[None]] = set()
        self._failure: Exception | None = None

    def spawn(self, work: Coroutine[Any, Any, None]) -> None:
        async def run() -> None:
            try:
                await work
            except PlaywrightError:
                pass  # Pages close while work is in flight; that is normal.
            except Exception as error:
                self._failure = self._failure or error

        task = asyncio.create_task(run())
        self._running.add(task)
        task.add_done_callback(self._running.discard)

    async def drain(self) -> None:
        while self._running:
            await asyncio.gather(*self._running)
        if self._failure:
            raise self._failure


class Gate:
    """Asks the policy about every request of the whole browser, redirect hops included."""

    def __init__(
        self, session: CDPSession, policy: Policy, on_block: Callable[[Reason, Request], None]
    ) -> None:
        self._session = session
        self._policy = policy
        self._on_block = on_block
        self._tasks = _Tasks()

    async def close(self) -> None:
        """Let everything already paused get its answer."""
        await self._tasks.drain()

    async def open(self) -> None:
        self._session.on("Fetch.requestPaused", lambda event: self._tasks.spawn(self._judge(event)))
        await self._session.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})

    async def _judge(self, event: dict[str, Any]) -> None:
        kind = event["resourceType"].lower()
        request = Request(
            method=event["request"]["method"],
            url=event["request"]["url"],
            resource_type=kind,
            is_page=kind == "document" and await self._is_top_level(event["frameId"]),
        )
        answer = {"requestId": event["requestId"]}
        # Any failure below leaves the request paused, so errors never open the gate.
        reason = await self._policy.admit(request)
        if reason is None:
            await self._session.send("Fetch.continueRequest", answer)
            return
        self._on_block(reason, request)
        # "Aborted" keeps the current page; the other reason would replace it with an error page.
        error = "Aborted" if request.is_page else "BlockedByClient"
        await self._session.send("Fetch.failRequest", {**answer, "errorReason": error})

    async def _is_top_level(self, frame_id: str) -> bool:
        # A page target has the same id as its main frame; embedded frames never match one.
        targets = await self._session.send("Target.getTargets")
        return any(
            target["targetId"] == frame_id and target["type"] == "page"
            for target in targets["targetInfos"]
        )


class Capture:
    """Records the API traffic of one browser context."""

    def __init__(
        self, redactor: Redactor, in_scope: Callable[[str], bool], emit: Callable[[Event], None]
    ) -> None:
        self._in_scope = in_scope
        self._redactor = redactor
        self._emit = emit
        self._tasks = _Tasks()
        self._in_flight: set[BrowserRequest] = set()
        self._last_activity = 0.0
        self.throttled = asyncio.Event()
        """Set when the site answers 429: the session must stop instead of insisting."""

    async def attach(self, context: BrowserContext) -> None:
        # Never connecting the route is enough; this only exists to report the attempt.
        await context.route_web_socket(re.compile(".*"), self._on_web_socket)
        # Playwright's "networkidle" never arrives when a navigation is aborted, so count here.
        context.on("request", self._on_start)
        context.on("requestfinished", self._on_end)
        context.on("requestfailed", self._on_end)
        context.on("requestfinished", lambda request: self._tasks.spawn(self._record(request)))
        context.on("requestfailed", self._record_unexecuted)

    def _on_start(self, request: BrowserRequest) -> None:
        if request.resource_type not in ENDLESS_TYPES:
            self._in_flight.add(request)
            self._last_activity = time.monotonic()

    def _on_end(self, request: BrowserRequest) -> None:
        self._in_flight.discard(request)
        self._last_activity = time.monotonic()

    async def idle(self, *, quiet: float, timeout: float) -> None:  # noqa: ASYNC109
        """Wait until there has been no traffic for ``quiet`` seconds, but not forever."""
        started = time.monotonic()
        while (now := time.monotonic()) - started < timeout:
            since = max(self._last_activity, started)
            if not self._in_flight and now - since >= quiet:
                return
            await asyncio.sleep(0.05)
        self._in_flight.clear()  # Whatever is left belongs to a request that hangs.

    async def drain(self) -> None:
        """Wait until every finished response has been recorded."""
        await self._tasks.drain()

    def report_block(self, reason: Reason, request: Request) -> None:
        origin = self._redactor.location(request.url).origin
        self._emit(RequestBlocked(reason, request.method, origin, request.resource_type))

    def _on_web_socket(self, socket: WebSocketRoute) -> None:
        self.report_block(Reason.WEBSOCKET, Request("GET", socket.url, "websocket"))

    def _page_of(self, request: BrowserRequest) -> Location | None:
        with contextlib.suppress(PlaywrightError):
            url = request.frame.url
            if urlsplit(url).scheme in ("http", "https"):
                return self._redactor.location(url)
        return None

    def _record_unexecuted(self, request: BrowserRequest) -> None:
        """Keep the shape of a blocked write: it documents an endpoint nobody called."""
        if request.resource_type not in API_TYPES or request.method in SAFE_METHODS:
            return
        if not self._in_scope(request.url):
            return
        media_type = media_type_of(request.headers.get("content-type"))
        body = self._redactor.body(request.post_data_buffer or b"", media_type)
        self._emit(
            ExchangeRecorded(
                Exchange(
                    method=request.method,
                    location=self._redactor.location(request.url),
                    page=self._page_of(request),
                    executed=False,
                    request_headers=custom_header_names(request.headers),
                    request_body=body,
                )
            )
        )

    async def _record(self, request: BrowserRequest) -> None:
        if request.resource_type not in API_TYPES or request.method not in SAFE_METHODS:
            return
        page = self._page_of(request)
        response = await request.response()
        if response is None:
            return
        if response.status == 429:
            self.throttled.set()
        media_type = media_type_of(response.headers.get("content-type"))
        body, note = None, None
        if media_type and is_json(media_type):
            try:
                raw = await response.body()
            except PlaywrightError:
                note = "unavailable"
            else:
                if len(raw) > MAX_BODY_BYTES:
                    note = "too_large"
                else:
                    body = self._redactor.body(raw, media_type)
                    note = "invalid_json" if raw and body is None else None
        self._emit(
            ExchangeRecorded(
                Exchange(
                    method=request.method,
                    location=self._redactor.location(request.url),
                    page=page,
                    executed=True,
                    status=response.status,
                    media_type=media_type,
                    request_headers=custom_header_names(request.headers),
                    response_body=body,
                    body_note=note,
                )
            )
        )


# Only WebSockets fall back to the SOCKS entry, and nothing listens on the discard port.
_NO_WEB_SOCKETS = [
    "--proxy-server=http=direct://;https=direct://;socks=127.0.0.1:9",
    "--proxy-bypass-list=<-loopback>",
]


@asynccontextmanager
async def open_context(
    policy: Policy, capture: Capture, *, user_agent_suffix: str, headless: bool = True
) -> AsyncIterator[BrowserContext]:
    """Start Chromium with a throwaway profile, gated by the policy before any page exists."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=headless, args=[policy.scope.resolver_flag(), *_NO_WEB_SOCKETS]
        )
        try:
            gate = Gate(await browser.new_browser_cdp_session(), policy, capture.report_block)
            await gate.open()
            probe = await browser.new_page()
            agent = await probe.evaluate("navigator.userAgent")
            await probe.close()
            context = await browser.new_context(
                user_agent=f"{agent} {user_agent_suffix}",
                service_workers="block",
                accept_downloads=False,
            )
            await capture.attach(context)
            yield context
            await context.close()
            await gate.close()
        finally:
            await browser.close()
