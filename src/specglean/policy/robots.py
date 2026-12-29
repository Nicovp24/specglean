"""robots.txt, following RFC 9309: missing file allows, unreachable file forbids."""

import asyncio
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin, urlsplit

import httpx2
from protego import Protego

MAX_REDIRECTS = 5
MAX_BYTES = 512 * 1024
_FORBID_ALL = "User-agent: *\nDisallow: /"

RobotsFetcher = Callable[[str], Awaitable[str]]


async def fetch_robots(url: str, *, user_agent: str, in_scope: Callable[[str], bool]) -> str:
    """Download a robots.txt, following redirects only while they stay in scope."""
    try:
        async with httpx2.AsyncClient(timeout=10, headers={"User-Agent": user_agent}) as client:
            for _ in range(MAX_REDIRECTS + 1):
                if not in_scope(url):
                    return _FORBID_ALL
                async with client.stream("GET", url) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if 400 <= response.status_code < 500:
                        return ""
                    if response.status_code != 200:
                        return _FORBID_ALL
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) >= MAX_BYTES:
                            break
                    return bytes(body[:MAX_BYTES]).decode("utf-8", errors="replace")
    except (httpx2.HTTPError, httpx2.InvalidURL):
        return _FORBID_ALL
    return ""  # RFC 9309 treats too many redirects as an unavailable file.


class Robots:
    """Caches one parsed robots.txt per origin."""

    def __init__(self, fetch: RobotsFetcher, agent: str) -> None:
        self._fetch = fetch
        self._agent = agent
        self._parsed: dict[str, Protego] = {}
        self._lock = asyncio.Lock()

    async def _rules(self, url: str) -> Protego:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc.rpartition('@')[2].lower()}"
        async with self._lock:  # A page fires many requests at once; ask only once.
            if origin not in self._parsed:
                self._parsed[origin] = Protego.parse(await self._fetch(f"{origin}/robots.txt"))
            return self._parsed[origin]

    async def allows(self, url: str) -> bool:
        return (await self._rules(url)).can_fetch(url, self._agent)

    async def crawl_delay(self, url: str) -> float:
        return float((await self._rules(url)).crawl_delay(self._agent) or 0)
