"""Budgets and pacing."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Limits:
    max_pages: int = 20
    max_requests: int = 500
    max_seconds: float = 120
    requests_per_second: float = 2

    def __post_init__(self) -> None:
        if min(self.max_pages, self.max_requests, self.max_seconds, self.requests_per_second) <= 0:
            raise ValueError("limits must be greater than zero")


class Pacer:
    """Spaces out the start of requests; concurrent callers queue up."""

    def __init__(self, clock: Clock = time.monotonic, sleep: Sleep = asyncio.sleep) -> None:
        self._clock = clock
        self._sleep = sleep
        self._next_slot = 0.0

    async def wait(self, interval: float, patience: float) -> bool:
        """Take the next slot, or return ``False`` at once if it is too far away."""
        now = self._clock()
        slot = max(now, self._next_slot)
        if slot - now >= patience:
            return False
        self._next_slot = slot + interval
        if slot > now:
            await self._sleep(slot - now)
        return True


@dataclass(slots=True)
class Budget:
    limits: Limits
    clock: Clock = time.monotonic
    pages: int = 0
    requests: int = 0
    out_of_time: bool = False
    """Set early when a request would have to wait past the deadline."""
    _started: float = field(init=False)

    def __post_init__(self) -> None:
        self._started = self.clock()

    @property
    def seconds_left(self) -> float:
        return max(0.0, self.limits.max_seconds - (self.clock() - self._started))

    def exhausted(self) -> str | None:
        """Name of the limit that stops all further traffic, if any."""
        if self.out_of_time or self.seconds_left == 0:
            return "max_seconds"
        if self.requests >= self.limits.max_requests:
            return "max_requests"
        return None
