import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pytest
import uvicorn
from fastapi import FastAPI, Request, Response

from examples.shop.app import create_app


@dataclass(frozen=True)
class Site:
    origin: str
    hits: list[tuple[str, str]]


@contextmanager
def serve(app: FastAPI, hits: list[tuple[str, str]]) -> Iterator[Site]:
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off", ws="none"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("test server did not start")
        time.sleep(0.01)
    try:
        yield Site(f"http://127.0.0.1:{listener.getsockname()[1]}", hits)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


@pytest.fixture
def outsider() -> Iterator[Site]:
    """A server that must never hear from us. Same host as the shop, different port."""
    app = FastAPI()
    hits: list[tuple[str, str]] = []

    @app.api_route("/{path:path}", methods=["GET", "POST", "HEAD", "OPTIONS"])
    def record(request: Request) -> Response:
        hits.append((request.method, request.url.path))
        return Response("{}", headers={"access-control-allow-origin": "*"})

    with serve(app, hits) as site:
        yield site


@pytest.fixture
def shop(outsider: Site) -> Iterator[Site]:
    app = create_app(external_origin=outsider.origin)
    with serve(app, app.state.hits) as site:
        yield site
