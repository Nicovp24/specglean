"""Command line interface."""

import asyncio
import json
import secrets
import threading
import webbrowser
from collections import Counter
from collections.abc import Callable, Coroutine
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer
import uvicorn

from specglean.capture.events import (
    ActionChosen,
    Event,
    ExchangeRecorded,
    PageFailed,
    PageVisited,
)
from specglean.capture.model import Exchange
from specglean.explore import HeuristicStrategy, ModelStrategy, improve_names
from specglean.generate import render_all
from specglean.infer import Api, infer_api
from specglean.llm import LLMError, LLMProvider, ProviderName, create_provider
from specglean.policy import Limits, ScopeError
from specglean.server.app import create_app
from specglean.server.live import LiveSession
from specglean.session import CaptureOptions, CaptureResult, StopReason, run_capture
from specglean.store import Store, StoreError

app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_enable=False)

Database = Annotated[Path, typer.Option("--db", help="SQLite file with the captured sessions.")]


class Agent(StrEnum):
    HEURISTIC = "heuristic"
    GEMINI = "gemini"
    OLLAMA = "ollama"
    RECORDED = "recorded"


@app.callback()
def main() -> None:
    """Infer an API specification from the requests a website makes."""


@app.command()
def capture(
    urls: Annotated[list[str], typer.Argument(help="Pages to open. Their hosts set the scope.")],
    allow_host: Annotated[
        list[str] | None,
        typer.Option(help="Extra host the pages may contact: HOST, HOST:PORT or *.HOST."),
    ] = None,
    max_pages: Annotated[int, typer.Option(min=1)] = 20,
    max_requests: Annotated[int, typer.Option(min=1)] = 500,
    max_seconds: Annotated[float, typer.Option(min=1)] = 120,
    rate: Annotated[float, typer.Option(min=0.01, help="Page and API requests per second.")] = 2,
    headed: Annotated[
        bool, typer.Option("--headed", help="Show the browser and drive it yourself.")
    ] = False,
    keep_values: Annotated[
        bool,
        typer.Option("--keep-values", help="Store real values. Only for sites with test data."),
    ] = False,
    db: Database = Path("specglean.db"),
) -> None:
    """Open pages in Chromium and record the API requests they make."""
    options = CaptureOptions(
        urls=urls,
        allow_hosts=allow_host or [],
        limits=Limits(max_pages, max_requests, max_seconds, rate),
        keep_values=keep_values,
        headed=headed,
    )
    _run_session(lambda store: run_capture(options, store, _print_event), db)


@app.command()
def explore(
    urls: Annotated[list[str], typer.Argument(help="Where to start. Their hosts set the scope.")],
    agent: Annotated[
        Agent, typer.Option(help="Who chooses the next action. The code limits the options.")
    ] = Agent.HEURISTIC,
    model: Annotated[str | None, typer.Option(help="Model, instead of the default one.")] = None,
    recording: Annotated[
        Path | None,
        typer.Option(help="File to replay with --agent recorded, or to save answers to."),
    ] = None,
    allow_host: Annotated[
        list[str] | None,
        typer.Option(help="Extra host the pages may contact: HOST, HOST:PORT or *.HOST."),
    ] = None,
    max_steps: Annotated[int, typer.Option(min=1)] = 40,
    max_pages: Annotated[int, typer.Option(min=1)] = 20,
    max_requests: Annotated[int, typer.Option(min=1)] = 500,
    max_seconds: Annotated[float, typer.Option(min=1)] = 300,
    rate: Annotated[float, typer.Option(min=0.01, help="Page and API requests per second.")] = 2,
    keep_values: Annotated[
        bool,
        typer.Option("--keep-values", help="Store real values. Only for sites with test data."),
    ] = False,
    db: Database = Path("specglean.db"),
) -> None:
    """Explore a site without supervision and record the API requests it makes."""

    async def run(store: Store) -> CaptureResult:
        provider = _provider(agent, model, recording)
        strategy = ModelStrategy(provider) if provider else HeuristicStrategy()
        options = CaptureOptions(
            urls=urls,
            allow_hosts=allow_host or [],
            limits=Limits(max_pages, max_requests, max_seconds, rate),
            keep_values=keep_values,
            strategy=strategy,
            max_steps=max_steps,
        )
        try:
            result = await run_capture(options, store, _print_event)
        finally:
            if provider:
                await provider.close()
        if isinstance(strategy, ModelStrategy) and strategy.failures:
            count = len(strategy.failures)
            typer.echo(f"The heuristic replaced the model {count}x: {strategy.failures[-1]}")
        return result

    _run_session(run, db)


def _provider(agent: Agent, model: str | None, recording: Path | None) -> LLMProvider | None:
    if agent is Agent.HEURISTIC:
        return None
    return create_provider(ProviderName(agent.value), model=model, recording=recording)


def _run_session(run: Callable[[Store], Coroutine[Any, Any, CaptureResult]], db: Path) -> None:
    try:
        with Store.open(db) as store:
            result = asyncio.run(run(store))
            typer.echo(f"\nSession {result.session_id}: {result.stop_reason}")
            _print_blocked(store, result.session_id)
    except (ScopeError, StoreError, LLMError) as error:
        raise typer.BadParameter(str(error)) from error
    if result.stop_reason is StopReason.REFUSED:
        typer.echo("The site refused the session, so it stopped. It will not be retried.", err=True)
        raise typer.Exit(3)


@app.command()
def show(
    session: Annotated[
        int | None, typer.Argument(help="Session id; the latest one if omitted.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print every stored exchange.")] = False,
    db: Database = Path("specglean.db"),
) -> None:
    """Summarise a captured session."""
    if not db.is_file():
        raise typer.BadParameter(f"{db} does not exist")
    try:
        with Store.open(db) as store:
            session_id = session if session is not None else store.latest_session()
            row = store.session(session_id) if session_id is not None else None
            if row is None:
                raise typer.BadParameter("session not found")
            exchanges = store.exchanges(row.id)
            if as_json:
                documents = [exchange.model_dump(mode="json") for exchange in exchanges]
                typer.echo(json.dumps(documents, indent=2))
                return
            typer.echo(f"Session {row.id}  {row.started_at}  {row.stop_reason or 'unfinished'}")
            for line, count in Counter(map(_describe, exchanges)).items():
                typer.echo(f"{count:>4}x  {line}")
            _print_blocked(store, row.id)
    except StoreError as error:
        raise typer.BadParameter(str(error)) from error


@app.command()
def generate(
    session: Annotated[
        int | None, typer.Argument(help="Session id; the latest one if omitted.")
    ] = None,
    out: Annotated[Path, typer.Option(help="Folder for the generated files.")] = Path("out"),
    force: Annotated[bool, typer.Option("--force", help="Overwrite files from before.")] = False,
    names_from: Annotated[
        Agent, typer.Option(help="Model that may suggest operation names and descriptions.")
    ] = Agent.HEURISTIC,
    model: Annotated[str | None, typer.Option(help="Model, instead of the default one.")] = None,
    recording: Annotated[
        Path | None, typer.Option(help="File with recorded answers, or to save them to.")
    ] = None,
    db: Database = Path("specglean.db"),
) -> None:
    """Write the OpenAPI document, the Python client and the MCP server of a session."""
    if not db.is_file():
        raise typer.BadParameter(f"{db} does not exist")
    try:
        with Store.open(db) as store:
            session_id = session if session is not None else store.latest_session()
            if session_id is None or store.session(session_id) is None:
                raise typer.BadParameter("session not found")
            api = infer_api(store.exchanges(session_id))
    except StoreError as error:
        raise typer.BadParameter(str(error)) from error
    if not api.endpoints:
        typer.echo("The session has no API endpoints.", err=True)
        raise typer.Exit(1)
    if names_from is not Agent.HEURISTIC:
        try:
            api, problem = asyncio.run(_improve(api, _provider(names_from, model, recording)))
        except LLMError as error:
            raise typer.BadParameter(str(error)) from error
        if problem:
            typer.echo(f"Kept the automatic names: {problem}", err=True)
    files = render_all(api)
    existing = [name for name in files if (out / name).exists()]
    if existing and not force:
        raise typer.BadParameter(f"{out} already has {', '.join(existing)}; use --force")
    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (out / name).write_text(content, encoding="utf-8", newline="\n")
        typer.echo(f"{out / name}")
    called = sum(endpoint.executed for endpoint in api.endpoints)
    typer.echo(f"{called} endpoints, {len(api.endpoints) - called} observed but not executed")


@app.command()
def ui(
    port: Annotated[int, typer.Option(min=1024, max=65535)] = 8200,
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open the interface in the default browser.")
    ] = True,
    db: Database = Path("specglean.db"),
) -> None:
    """Watch the exploration live in a local web interface."""
    token = secrets.token_urlsafe(24)
    # The fragment never leaves the browser, so the token stays out of logs and referrers.
    address = f"http://127.0.0.1:{port}/#token={token}"
    server = create_app(LiveSession(db), token=token, port=port)
    typer.echo(f"Open {address}\nPress Ctrl+C to stop.")
    if open_browser:
        threading.Timer(1, webbrowser.open, [address]).start()
    uvicorn.run(server, host="127.0.0.1", port=port, log_level="warning")


async def _improve(api: Api, provider: LLMProvider | None) -> tuple[Api, str | None]:
    if provider is None:
        return api, None
    try:
        return await improve_names(api, provider)
    finally:
        await provider.close()


def _describe(exchange: Exchange) -> str:
    outcome = str(exchange.status) if exchange.executed else "observed, not executed"
    return f"{exchange.method:<7} {exchange.location}  [{outcome}]"


def _print_event(event: Event) -> None:
    match event:
        case PageVisited(location, status):
            typer.echo(f"page    {location}  [{status}]")
        case PageFailed(location, error):
            typer.echo(f"page    {location}  [{error}]")
        case ExchangeRecorded(exchange):
            typer.echo(f"  {_describe(exchange)}")
        case ActionChosen(step, kind, label, target, chosen_by, _):
            typer.echo(f"{step:>4}    {kind} {label!r} on {target}  ({chosen_by})")
        case _:
            pass


def _print_blocked(store: Store, session_id: int) -> None:
    rows = store.blocked(session_id)
    if rows:
        typer.echo("Blocked:")
    for row in rows:
        typer.echo(f"{row.count:>4}x  {row.reason:<14} {row.method:<7} {row.origin}")
    if any(row.reason == "out_of_scope" for row in rows):
        typer.echo("If a page looks broken, one of those hosts may need --allow-host.")
