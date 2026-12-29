"""Command line interface."""

import asyncio
import json
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer

from specglean.capture.events import Event, ExchangeRecorded, PageFailed, PageVisited
from specglean.capture.model import Exchange
from specglean.generate import render_all
from specglean.infer import infer_api
from specglean.policy import Limits, ScopeError
from specglean.session import CaptureOptions, StopReason, run_capture
from specglean.store import Store, StoreError

app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_enable=False)

Database = Annotated[Path, typer.Option("--db", help="SQLite file with the captured sessions.")]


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
    try:
        options = CaptureOptions(
            urls=urls,
            allow_hosts=allow_host or [],
            limits=Limits(max_pages, max_requests, max_seconds, rate),
            keep_values=keep_values,
            headed=headed,
        )
        with Store.open(db) as store:
            result = asyncio.run(run_capture(options, store, _print_event))
            typer.echo(f"\nSession {result.session_id}: {result.stop_reason}")
            _print_blocked(store, result.session_id)
    except (ScopeError, StoreError) as error:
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
