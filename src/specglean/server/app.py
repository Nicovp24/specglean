"""Local web server for the interface.

Any website the user visits can send requests to localhost, so listening on 127.0.0.1 is not a
protection by itself. ``Host`` defeats DNS rebinding, ``Origin`` other sites, and the token
other programs that do not know it.
"""

import asyncio
import contextlib
import hmac
import io
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, WebSocket
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocketDisconnect

from specglean.llm import LLMError
from specglean.policy import ScopeError
from specglean.server.live import LiveSession, SessionRequest

STATIC = Path(__file__).parent / "static"
_NOT_BUILT = """<!doctype html><title>specglean</title><p>The interface is not built yet. Run:
<pre>cd web\nnpm ci\nnpm run build</pre>"""
_CSP = (
    "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)


def create_app(live: LiveSession, *, token: str, port: int, static: Path = STATIC) -> FastAPI:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{host}" for host in hosts}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await live.stop()

    app = FastAPI(title="specglean", openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        origin = request.headers.get("origin")
        if request.headers.get("host") not in hosts or (origin and origin not in origins):
            return Response("Forbidden", status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = _CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def authorised(authorization: Annotated[str, Header()] = "") -> None:
        if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Open the address printed by specglean, token included.")

    @app.post("/api/session", status_code=202, dependencies=[Depends(authorised)])
    async def start(request: SessionRequest) -> None:
        if live.running:
            raise HTTPException(409, "A session is already running.")
        try:
            live.start(request)
        except (ScopeError, LLMError) as error:
            raise HTTPException(422, str(error)) from error

    @app.delete("/api/session", status_code=204, dependencies=[Depends(authorised)])
    async def stop() -> None:
        await live.stop()

    @app.get("/api/archive", dependencies=[Depends(authorised)])
    async def archive() -> Response:
        if not live.snapshot.files:
            raise HTTPException(404, "Nothing has been generated yet.")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as file:
            for name, content in live.snapshot.files.items():
                file.writestr(name, content)
        return Response(buffer.getvalue(), media_type="application/zip")

    @app.websocket("/api/live")
    async def updates(socket: WebSocket) -> None:
        if socket.headers.get("host") not in hosts or socket.headers.get("origin") not in origins:
            await socket.close(1008)
            return
        await socket.accept()
        with contextlib.suppress(WebSocketDisconnect, TimeoutError):
            async with asyncio.timeout(5):
                given = await socket.receive_text()
            if not hmac.compare_digest(given.encode(), token.encode()):
                await socket.close(1008)
                return
            await _stream(socket, live)

    if (static / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static, html=True))
    else:

        @app.get("/")
        async def not_built() -> HTMLResponse:
            return HTMLResponse(_NOT_BUILT)

    return app


async def _stream(socket: WebSocket, live: LiveSession) -> None:
    async def send() -> None:
        async for update in live.updates():
            if isinstance(update, bytes):
                await socket.send_bytes(update)
            else:
                await socket.send_text(update)

    sender = asyncio.create_task(send())
    try:
        while True:  # Nothing is expected; this only notices when the other side leaves.
            await socket.receive_text()
    finally:
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
            await sender
