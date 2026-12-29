"""The single decision point for every request the browser wants to make."""

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import parse_qsl, unquote, urlsplit

from specglean.policy.limits import Budget, Pacer
from specglean.policy.robots import Robots
from specglean.policy.scope import Scope

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
PACED_TYPES = frozenset({"document", "xhr", "fetch", "eventsource", "ping"})
_INLINE_SCHEMES = ("data:", "blob:", "about:")

# GET is only safe by convention. These names are matched against whole path segments, so
# "/logout" is refused while "/articles/how-to-remove-stains" is not.
_ACTIONS = frozenset(
    [
        "addtocart",
        "buy",
        "checkout",
        "deactivate",
        "delete",
        "destroy",
        "logoff",
        "logout",
        "purchase",
        "remove",
        "signoff",
        "signout",
        "unsubscribe",
    ]
)
_ACTION_PARAMETERS = frozenset({"action", "cmd", "do", "method", "op"})


class Reason(StrEnum):
    OUT_OF_SCOPE = "out_of_scope"
    UNSAFE_METHOD = "unsafe_method"
    UNSAFE_PATH = "unsafe_path"
    ROBOTS = "robots"
    PAGE_LIMIT = "page_limit"
    BUDGET = "budget"
    WEBSOCKET = "websocket"


@dataclass(frozen=True, slots=True)
class Request:
    method: str
    url: str
    resource_type: str
    is_page: bool = False
    """A top-level navigation, which counts against the page limit."""


def _squash(text: str) -> str:
    return re.sub(r"[-_.\s]", "", unquote(text)).lower()


def is_unsafe_path(url: str) -> bool:
    parts = urlsplit(url)
    if any(_squash(segment) in _ACTIONS for segment in parts.path.split("/")):
        return True
    return any(
        _squash(name) in _ACTIONS
        or (name.lower() in _ACTION_PARAMETERS and _squash(value) in _ACTIONS)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
    )


class Policy:
    def __init__(
        self, scope: Scope, robots: Robots, budget: Budget, pacer: Pacer | None = None
    ) -> None:
        self.scope = scope
        self.budget = budget
        self._robots = robots
        self._pacer = pacer or Pacer()

    async def admit(self, request: Request) -> Reason | None:
        """Return why a request must be blocked, or wait for its turn and return ``None``."""
        if request.url.startswith(_INLINE_SCHEMES):
            return None
        if reason := await self._refusal(request):
            return reason
        # Counted before any await: concurrent requests must not slip past the limit together.
        self.budget.requests += 1
        self.budget.pages += request.is_page
        if request.resource_type in PACED_TYPES:
            interval = 1 / self.budget.limits.requests_per_second
            interval = max(interval, await self._robots.crawl_delay(request.url))
            if not await self._pacer.wait(interval, self.budget.seconds_left):
                self.budget.out_of_time = True
                return Reason.BUDGET
        return None

    async def _refusal(self, request: Request) -> Reason | None:
        if not self.scope.allows(request.url):
            return Reason.OUT_OF_SCOPE
        if request.method.upper() not in SAFE_METHODS:
            return Reason.UNSAFE_METHOD
        if is_unsafe_path(request.url):
            return Reason.UNSAFE_PATH
        if not await self._robots.allows(request.url):
            return Reason.ROBOTS
        if self.budget.exhausted():
            return Reason.BUDGET
        if request.is_page and self.budget.pages >= self.budget.limits.max_pages:
            return Reason.PAGE_LIMIT
        return None
