"""Measure explorers against sites whose API is known.

    uv run python -m benchmark.run --agent heuristic --site shop --site transit --runs 3

Every run is a real exploration and its raw result is appended to benchmark/results. Nothing here
estimates or fills in missing numbers: an agent that was not run is reported as pending.
"""

import argparse
import asyncio
import json
import platform
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI

from examples.shop.app import create_app as create_shop
from examples.transit.app import create_app as create_transit
from specglean.capture.events import ActionChosen, Event
from specglean.evaluate import evaluate
from specglean.explore import HeuristicStrategy, ModelStrategy
from specglean.generate import to_openapi
from specglean.infer import infer_api
from specglean.llm import ProviderName, create_provider
from specglean.policy import Limits
from specglean.session import CaptureOptions, run_capture
from specglean.store import Store

SITES = {"shop": create_shop, "transit": create_transit}
RESULTS = Path(__file__).parent / "results"
LIMITS = Limits(max_pages=60, max_requests=2000, max_seconds=900, requests_per_second=20)


@contextmanager
def _serve(app: FastAPI) -> Iterator[str]:
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _commit() -> str:
    command = ["git", "describe", "--always", "--dirty", "--exclude=*"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    return result.stdout.strip() or "unknown"


async def measure(site: str, agent: str, model: str | None, max_steps: int) -> dict[str, Any]:
    app = SITES[site]()
    provider = None
    if agent != "heuristic":
        provider = create_provider(ProviderName(agent), model=model)
    strategy = ModelStrategy(provider) if provider else HeuristicStrategy()
    steps: list[str] = []

    def note(event: Event) -> None:
        if isinstance(event, ActionChosen):
            steps.append(f"{event.kind} {event.label}")

    try:
        with tempfile.TemporaryDirectory() as folder, _serve(app) as url:
            options = CaptureOptions(
                urls=[url], limits=LIMITS, strategy=strategy, max_steps=max_steps
            )
            started = time.perf_counter()
            with Store.open(Path(folder) / "run.db") as store:
                result = await run_capture(options, store, note)
                seconds = time.perf_counter() - started
                document = to_openapi(infer_api(store.exchanges(result.session_id)))
    finally:
        if provider:
            await provider.close()
    score = evaluate(document, app.openapi())
    return {
        "site": site,
        "agent": agent,
        "model": provider.name if provider else None,
        "max_steps": max_steps,
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": _commit(),
        "platform": platform.platform(),
        "seconds": round(seconds, 1),
        "stop_reason": str(result.stop_reason),
        "steps": steps,
        "model_failures": strategy.failures if isinstance(strategy, ModelStrategy) else [],
        "score": asdict(score),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m benchmark.run", description=__doc__)
    parser.add_argument("--agent", choices=["heuristic", "gemini", "ollama"], required=True)
    parser.add_argument("--model")
    parser.add_argument("--site", choices=sorted(SITES), action="append", required=True)
    parser.add_argument("--steps", type=int, action="append", help="step limit (default 40)")
    parser.add_argument("--runs", type=int, default=1)
    arguments = parser.parse_args()
    RESULTS.mkdir(exist_ok=True)
    for site in arguments.site:
        output = RESULTS / f"{site}-{arguments.agent}.jsonl"
        for max_steps in arguments.steps or [40]:
            for number in range(1, arguments.runs + 1):
                result = await measure(site, arguments.agent, arguments.model, max_steps)
                with output.open("a", encoding="utf-8", newline="\n") as file:
                    file.write(json.dumps(result) + "\n")
                score = result["score"]
                print(
                    f"{site} {arguments.agent} steps<={max_steps} run {number}: "
                    f"{score['found']}/{score['expected']} endpoints, "
                    f"{len(score['false_positives'])} false, "
                    f"{score['fields_correct']}/{score['fields_expected']} fields, "
                    f"{len(result['steps'])} steps, {result['seconds']} s, "
                    f"{len(result['model_failures'])} model failures",
                    flush=True,
                )


if __name__ == "__main__":
    asyncio.run(main())
