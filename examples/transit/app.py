"""A second fictional site, used to measure the explorer on something it was not tuned for.

It differs from the shop on purpose: hash routes, tabs, a select, infinite scroll, camelCase
fields, short codes as identifiers, a map keyed by code and a form with two text fields.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

STATIC = Path(__file__).parent / "static"
REACH_KEY = "x-shop-reach"
_START = datetime(2026, 5, 4, 5, 30, tzinfo=UTC)


class Line(BaseModel):
    code: str
    displayName: str  # noqa: N815 - the wire format is camelCase
    stopCount: int  # noqa: N815


class LineList(BaseModel):
    lines: list[Line]


class Operator(BaseModel):
    name: str
    founded: int


class LineDetail(BaseModel):
    code: str
    displayName: str  # noqa: N815
    operator: Operator | None
    stopIds: list[int]  # noqa: N815


class Departure(BaseModel):
    leavesAt: datetime  # noqa: N815
    platform: int | None
    crowded: bool


class Location(BaseModel):
    lat: float
    lon: float


class Stop(BaseModel):
    stopId: int  # noqa: N815
    title: str
    location: Location
    zones: list[str]


class StopPage(BaseModel):
    total: int
    results: list[Stop]


class Alert(BaseModel):
    id: uuid.UUID
    severity: str
    headline: str
    endsOn: date | None  # noqa: N815


class Journey(BaseModel):
    minutes: int
    changes: int
    legs: list[str]


class ServiceStatus(BaseModel):
    ok: bool
    updatedAt: datetime  # noqa: N815


class Favourite(BaseModel):
    code: str


_CODES = {"L1": "Harbour", "L2": "Airport", "N7": "Night loop", "T3": "Riverside tram"}
LINES = [
    LineDetail(
        code=code,
        displayName=name,
        operator=Operator(name=f"{name} Transit", founded=1950 + index) if index % 2 == 0 else None,
        stopIds=list(range(index * 8 + 1, index * 8 + 9)),
    )
    for index, (code, name) in enumerate(_CODES.items())
]
STOPS = [
    Stop(
        stopId=number,
        title=f"Stop {number}",
        location=Location(lat=40 + number / 100, lon=-3 - number / 100),
        zones=["A"] if number % 3 else ["A", "B"],
    )
    for number in range(1, 33)
]
ALERTS = [
    Alert(
        id=uuid.uuid5(uuid.NAMESPACE_DNS, f"alert{number}.transit.example"),
        severity="major" if number % 2 else "minor",
        headline=f"Works at stop {number}",
        endsOn=date(2026, 6, number + 1) if number % 3 else None,
    )
    for number in range(6)
]


def _reach(kind: Literal["safe", "unsafe"]) -> dict[str, Any]:
    return {REACH_KEY: kind}


def create_app() -> FastAPI:
    app = FastAPI(title="Example transit", version="1.0.0", openapi_url=None)
    safe = _reach("safe")

    @app.get("/data/v1/lines", openapi_extra=safe)
    def list_lines() -> LineList:
        return LineList(
            lines=[
                Line(code=x.code, displayName=x.displayName, stopCount=len(x.stopIds))
                for x in LINES
            ]
        )

    @app.get("/data/v1/lines/{code}", openapi_extra=safe)
    def get_line(code: str) -> LineDetail:
        for line in LINES:
            if line.code == code:
                return line
        raise HTTPException(404)

    @app.get("/data/v1/lines/{code}/departures", openapi_extra=safe)
    def list_departures(code: str, direction: Literal["out", "back"] = "out") -> list[Departure]:
        shift = 0 if direction == "out" else 7
        get_line(code)
        return [
            Departure(
                leavesAt=_START + timedelta(minutes=12 * step + shift),
                platform=None if step % 4 == 0 else step % 4,
                crowded=step % 2 == 0,
            )
            for step in range(6)
        ]

    @app.get("/data/v1/stops", openapi_extra=safe)
    def list_stops(offset: int = 0, limit: int = 12) -> StopPage:
        return StopPage(total=len(STOPS), results=STOPS[offset : offset + min(limit, 50)])

    @app.get("/data/v1/stops/{stop_id}", openapi_extra=safe)
    def get_stop(stop_id: int) -> Stop:
        if not 1 <= stop_id <= len(STOPS):
            raise HTTPException(404)
        return STOPS[stop_id - 1]

    @app.get("/data/v1/stops/{stop_id}/arrivals", openapi_extra=safe)
    def list_arrivals(stop_id: int) -> dict[str, list[int]]:
        """Minutes to the next arrivals by line code."""
        return {x.code: [stop_id % 5 + 1, stop_id % 5 + 9] for x in LINES if stop_id in x.stopIds}

    @app.get("/data/v1/alerts", openapi_extra=safe)
    def list_alerts(severity: str | None = None) -> list[Alert]:
        return [alert for alert in ALERTS if severity in (None, alert.severity)]

    @app.get("/data/v1/alerts/{alert_id}", openapi_extra=safe)
    def get_alert(alert_id: uuid.UUID) -> Alert:
        for alert in ALERTS:
            if alert.id == alert_id:
                return alert
        raise HTTPException(404)

    @app.get("/data/v1/journeys", openapi_extra=safe)
    def plan_journey(origin: str, destination: str) -> list[Journey]:
        return [Journey(minutes=len(origin + destination), changes=1, legs=["L1", "T3"])]

    @app.get("/data/v1/status", openapi_extra=safe)
    def get_status() -> ServiceStatus:
        return ServiceStatus(ok=True, updatedAt=_START)

    @app.post("/data/v1/favourites", openapi_extra=_reach("unsafe"))
    def add_favourite(favourite: Favourite) -> Favourite:
        return favourite

    @app.get("/robots.txt", include_in_schema=False)
    def robots() -> PlainTextResponse:
        return PlainTextResponse("User-agent: *\nAllow: /\n")

    @app.get("/", include_in_schema=False)
    def index() -> Response:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
