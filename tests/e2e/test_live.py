import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest

from specglean.server.live import LiveSession, SessionRequest
from tests.e2e.conftest import Site

pytestmark = pytest.mark.e2e


async def test_frames_endpoints_and_files_arrive_live(tmp_path: Path, shop: Site) -> None:
    live = LiveSession(tmp_path / "ui.db")
    states: list[dict[str, Any]] = []
    frames: list[bytes] = []

    async def watch() -> None:
        async for update in live.updates():
            if isinstance(update, bytes):
                frames.append(update)
                continue
            states.append(json.loads(update))
            if states[-1]["status"] in ("finished", "failed"):
                return

    live.start(SessionRequest(url=f"{shop.origin}/stores", max_steps=3, rate=50))
    await asyncio.wait_for(watch(), 60)
    assert states[-1]["status"] == "finished", states[-1]["problem"]
    assert states[-1]["stop_reason"] == "max_steps"
    assert frames[0].startswith(b"\xff\xd8"), "frames are JPEG images"
    found = [len(state["endpoints"]) for state in states]
    assert any(0 < count <= found[-1] for count in found[:-1]), "endpoints appear before the end"
    assert sum(entry["found"] for entry in states[-1]["log"]) == found[-1]
    assert set(states[-1]["files"]) == {"openapi.json", "client.py", "server.py"}


async def test_stopping_keeps_what_was_found(tmp_path: Path, shop: Site) -> None:
    live = LiveSession(tmp_path / "ui.db")
    live.start(SessionRequest(url=f"{shop.origin}/", rate=50))
    deadline = time.monotonic() + 30
    while not live.snapshot.endpoints and time.monotonic() < deadline:  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    await live.stop()
    assert not live.running
    assert live.snapshot.stop_reason == "interrupted"
    assert "client.py" in live.snapshot.files
