from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from specglean.server.app import create_app
from specglean.server.live import LiveSession

ORIGIN = "http://127.0.0.1:8200"
SOCKET = "ws://127.0.0.1:8200/api/live"
AUTH = {"Authorization": "Bearer t0ken"}


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(LiveSession(tmp_path / "ui.db"), token="t0ken", port=8200)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client


def test_other_hosts_and_origins_are_rejected(client: TestClient) -> None:
    assert client.get("/").status_code == 200
    assert client.get("/", headers={"host": "evil.test:8200"}).status_code == 403
    body = {"url": "https://shop.test"}
    evil = {**AUTH, "origin": "https://evil.test"}
    assert client.post("/api/session", json=body, headers=evil).status_code == 403


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/api/session"), ("DELETE", "/api/session"), ("GET", "/api/archive")],
)
def test_the_token_is_required(client: TestClient, method: str, path: str) -> None:
    body = {"url": "https://shop.test"} if method == "POST" else None
    assert client.request(method, path, json=body).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"url": "file:///etc/passwd"},
        {"url": "https://a.test", "allow_hosts": ["a b"]},
        {"url": "https://a.test", "rate": 0},
        {"url": "https://a.test", "headed": True},
    ],
)
def test_invalid_sessions_do_not_start(client: TestClient, body: dict[str, Any]) -> None:
    assert client.post("/api/session", json=body, headers=AUTH).status_code == 422


def test_live_socket_needs_origin_and_token(client: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(SOCKET, headers={"origin": "https://evil.test"}) as socket,
    ):
        socket.receive_text()
    with client.websocket_connect(SOCKET, headers={"origin": ORIGIN}) as socket:
        socket.send_text("wrong")
        with pytest.raises(WebSocketDisconnect):
            socket.receive_text()
    with client.websocket_connect(SOCKET, headers={"origin": ORIGIN}) as socket:
        socket.send_text("t0ken")
        assert socket.receive_json()["status"] == "idle"
