"""What a session reports while it runs."""

from dataclasses import dataclass

from specglean.capture.model import Exchange, Location
from specglean.policy import Reason


@dataclass(frozen=True, slots=True)
class PageVisited:
    location: Location
    status: int | None


@dataclass(frozen=True, slots=True)
class ExchangeRecorded:
    exchange: Exchange


@dataclass(frozen=True, slots=True)
class RequestBlocked:
    reason: Reason
    method: str
    origin: str
    resource_type: str


@dataclass(frozen=True, slots=True)
class PageFailed:
    location: Location
    error: str


@dataclass(frozen=True, slots=True)
class ActionChosen:
    step: int
    kind: str
    label: str
    target: str
    chosen_by: str
    reason: str


Event = ActionChosen | PageVisited | ExchangeRecorded | RequestBlocked | PageFailed
