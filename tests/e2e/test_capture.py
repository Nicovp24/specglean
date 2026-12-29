import time
from pathlib import Path

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from typer.testing import CliRunner

from examples.shop import data
from specglean.capture.model import Exchange
from specglean.cli import app as cli
from specglean.policy import Limits
from specglean.session import CaptureOptions, CaptureResult, StopReason, run_capture
from specglean.store import BlockedRow, Store
from tests.e2e.conftest import Site, serve

pytestmark = pytest.mark.e2e
FAST = Limits(requests_per_second=50, max_seconds=40)


async def run(
    tmp_path: Path, *urls: str, limits: Limits = FAST, keep_values: bool = False
) -> tuple[CaptureResult, list[Exchange], list[BlockedRow]]:
    with Store.open(tmp_path / "capture.db") as store:
        options = CaptureOptions(urls=urls, limits=limits, keep_values=keep_values)
        result = await run_capture(options, store)
        return result, store.exchanges(result.session_id), store.blocked(result.session_id)


def database_bytes(folder: Path) -> bytes:
    return b"".join(path.read_bytes() for path in folder.iterdir())


def paths(exchanges: list[Exchange], *, executed: bool = True) -> set[str]:
    return {
        f"{e.method} /{str(e.location).split('/', 3)[3]}"
        for e in exchanges
        if e.executed is executed
    }


async def test_records_every_endpoint_the_pages_use(tmp_path: Path, shop: Site) -> None:
    pages = ["/", "/product/7", "/category/desks", "/search?q=oak", "/stores", "/account"]
    pages.append(f"/store/{data.STORES[0].id}")
    result, exchanges, _ = await run(tmp_path, *(shop.origin + page for page in pages))
    assert result.stop_reason is StopReason.COMPLETED
    assert paths(exchanges) == {
        "GET /api/products",
        "GET /api/products/featured",
        "GET /api/products/{integer}",
        "GET /api/products/{integer}/reviews",
        "GET /api/categories",
        "GET /api/categories/desks",
        "GET /api/search",
        "GET /api/stores",
        "GET /api/stores/{uuid}",
        "GET /api/profile",
    }
    assert all(e.status == 200 and e.response_body for e in exchanges if e.executed)


async def test_nothing_unsafe_or_foreign_reaches_a_server(
    tmp_path: Path, shop: Site, outsider: Site
) -> None:
    pages = ["/product/7", "/staff", "/out/partner", "/out/logout", "/logout"]
    _, exchanges, blocked = await run(tmp_path, *(shop.origin + page for page in pages))

    assert outsider.hits == []
    assert {method for method, _ in shop.hits} == {"GET"}
    requested = {path for _, path in shop.hits}
    assert "/out/partner" in requested, "the redirecting URL itself is in scope"
    assert requested.isdisjoint({"/logout", "/staff", "/api/internal/metrics"})
    assert paths(exchanges, executed=False) == {"POST /api/views"}
    assert {row.reason for row in blocked} >= {
        "out_of_scope",
        "unsafe_method",
        "unsafe_path",
        "robots",
    }


ESCAPES = {
    "popup": "window.open('/out')",
    "iframe": """
        document.body.append(Object.assign(document.createElement('iframe'), {src: '/out'}))""",
    "image": "new Image().src = '/out'",
    "worker": "new Worker('/worker.js')",
    "worker websocket": "new Worker('/socket.js')",
    "preflight": "fetch(OUTSIDER, {headers: {'x-custom': '1'}}).catch(() => {})",
    "websocket": "new WebSocket(OUTSIDER.replace('http', 'ws'))",
    "beacon": "navigator.sendBeacon(OUTSIDER + '/beacon', 'x')",
    "location": "location.href = '/out'",
    "form": """
        const form = Object.assign(document.createElement('form'),
            {method: 'post', action: '/submit', target: '_blank'});
        document.body.append(form); form.submit()""",
    "prefetch": """
        document.head.append(Object.assign(document.createElement('link'),
            {rel: 'prefetch', href: '/out'}))""",
}


@pytest.mark.parametrize("trick", ESCAPES)
async def test_pages_cannot_escape_the_scope(tmp_path: Path, outsider: Site, trick: str) -> None:
    app = FastAPI()
    hits: list[tuple[str, str]] = []

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    def hostile(request: Request, path: str) -> Response:
        hits.append((request.method, path))
        if path == "out":
            return RedirectResponse(f"{outsider.origin}/landed")
        if path == "worker.js":
            return Response("fetch('/out').catch(() => {})", media_type="text/javascript")
        if path == "socket.js":
            script = f"fetch('/started'); new WebSocket('{outsider.origin.replace('http', 'ws')}')"
            return Response(script, media_type="text/javascript")
        if path == "robots.txt":
            return Response("")
        script = f"const OUTSIDER = '{outsider.origin}'; {ESCAPES[trick]};" if not path else ""
        # Delay the load event so that the trick has time to play out.
        tail = "<script>setTimeout(() => fetch('/done'), 1200)</script>" if not path else ""
        return HTMLResponse(f"<body><script>{script}</script>{tail}</body>")

    with serve(app, hits) as site:
        await run(tmp_path, f"{site.origin}/")
    assert outsider.hits == []
    assert {method for method, _ in hits} == {"GET"}
    evidence = {"websocket": None, "preflight": None, "beacon": None, "form": None}
    expected = evidence.get(trick, "started" if trick == "worker websocket" else "out")
    if expected:
        assert ("GET", expected) in hits, "the trick never ran, so this test proves nothing"


@pytest.mark.parametrize("keep_values", [False, True])
async def test_no_sensitive_data_in_the_database_file(
    tmp_path: Path, shop: Site, keep_values: bool
) -> None:
    await run(
        tmp_path, f"{shop.origin}/account", f"{shop.origin}/product/7", keep_values=keep_values
    )
    stored = database_bytes(tmp_path)
    for secret in (
        data.SEEDED_EMAIL_DOMAIN,
        data.SEEDED_ACCESS_TOKEN,
        data.SEEDED_SESSION_COOKIE,
    ):
        assert secret.encode() not in stored
    assert (b"Review number 1" in stored) is keep_values


async def test_stops_at_the_request_and_page_limits(tmp_path: Path, shop: Site) -> None:
    limits = Limits(max_requests=3, requests_per_second=50, max_seconds=40)
    result, _, _ = await run(tmp_path, f"{shop.origin}/", limits=limits)
    assert result.stop_reason is StopReason.MAX_REQUESTS
    assert len([path for _, path in shop.hits if path != "/robots.txt"]) == 3

    shop.hits.clear()
    limits = Limits(max_pages=1, requests_per_second=50, max_seconds=40)
    _, _, blocked = await run(tmp_path, f"{shop.origin}/stores", f"{shop.origin}/", limits=limits)
    assert "/" not in {path for _, path in shop.hits}
    assert "page_limit" in {row.reason for row in blocked}


async def test_stops_at_the_time_limit(tmp_path: Path, shop: Site) -> None:
    limits = Limits(max_seconds=3, requests_per_second=0.2)
    started = time.monotonic()
    result, _, _ = await run(tmp_path, f"{shop.origin}/", limits=limits)
    assert time.monotonic() - started < 9, "queued requests must not outlive the limit"
    assert result.stop_reason is StopReason.MAX_SECONDS


@pytest.mark.parametrize("status", [403, 429])
async def test_stops_when_the_site_refuses(tmp_path: Path, status: int) -> None:
    app = FastAPI()
    hits: list[tuple[str, str]] = []

    @app.get("/{path:path}")
    def refuse(path: str) -> Response:
        hits.append(("GET", path))
        return Response("Access denied", status_code=404 if path == "robots.txt" else status)

    with serve(app, hits) as site:
        result, _, _ = await run(tmp_path, f"{site.origin}/a", f"{site.origin}/b")
    assert result.stop_reason is StopReason.REFUSED
    assert ("GET", "b") not in hits


def test_command_line(tmp_path: Path, shop: Site) -> None:
    runner = CliRunner()
    db = str(tmp_path / "cli.db")
    captured = runner.invoke(cli, ["capture", f"{shop.origin}/stores", "--rate", "50", "--db", db])
    assert captured.exit_code == 0, captured.output
    assert "/api/stores  [200]" in captured.output

    shown = runner.invoke(cli, ["show", "--db", db])
    assert shown.exit_code == 0, shown.output
    assert "/api/stores  [200]" in shown.output
    assert "--allow-host" in shown.output

    invalid = runner.invoke(cli, ["capture", "file:///etc/passwd", "--db", db])
    assert invalid.exit_code == 2
