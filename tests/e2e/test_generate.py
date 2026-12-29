"""Capture the shop once, then check everything generated from it against the real thing."""

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters
from openapi_spec_validator import validate

from examples.shop import data
from examples.shop.__main__ import reference_spec
from examples.shop.app import create_app
from specglean.evaluate import evaluate
from specglean.generate import render_all
from specglean.infer import infer_api
from specglean.policy import Limits
from specglean.session import CaptureOptions, run_capture
from specglean.store import Store
from tests.e2e.conftest import Site, serve

pytestmark = [pytest.mark.e2e, pytest.mark.xdist_group("generated shop")]
PAGES = [
    "/",
    *(f"/product/{number}" for number in (1, 4, 6, 7, 12)),
    *("/category/desks", "/category/lamps", "/search?q=oak", "/search?q=steel"),
    *("/stores", f"/store/{data.STORES[0].id}", f"/store/{data.STORES[1].id}", "/account"),
]


@pytest.fixture(scope="module")
def site() -> Iterator[Site]:
    app = create_app()
    with serve(app, app.state.hits) as shop:
        yield shop


@pytest.fixture(scope="module")
def generated(site: Site, tmp_path_factory: pytest.TempPathFactory) -> Path:
    import asyncio

    folder = tmp_path_factory.mktemp("generated")
    options = CaptureOptions(
        urls=[site.origin + page for page in PAGES],
        limits=Limits(requests_per_second=50, max_seconds=60),
    )
    with Store.open(folder / "shop.db") as store:
        result = asyncio.run(run_capture(options, store))
        api = infer_api(store.exchanges(result.session_id))
    for name, content in render_all(api).items():
        (folder / name).write_text(content, encoding="utf-8")
    return folder


def test_specification_matches_the_reference(generated: Path) -> None:
    document = json.loads((generated / "openapi.json").read_text(encoding="utf-8"))
    validate(document)
    score = evaluate(document, reference_spec())
    assert score.missing == (("GET", "/api/search/suggestions"),), "only typing triggers it"
    assert score.false_positives == ()
    assert score.wrong_fields == ()


def run_python(folder: Path, code: str) -> Any:
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], cwd=folder, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_client_talks_to_the_real_api(generated: Path) -> None:
    code = f"""
import asyncio, json
from uuid import UUID
from client import ApiError, AsyncClient, Client

with Client() as client:
    page = client.list_products(page=2, sort="price")
    product = client.get_product(12)
    store = client.get_store(UUID({str(data.STORES[2].id)!r}))
    try:
        client.get_product(9999)
        missing = None
    except ApiError as error:
        missing = error.status

async def main():
    async with AsyncClient() as client:
        return await client.list_product_reviews(7)

print(json.dumps([page.page, len(page.items), product.warranty_months, str(product.created_at),
                  store.city, missing, len(asyncio.run(main()).items)]))
"""
    result = run_python(generated, code)
    assert result == [2, 12, 24, "2026-01-13 09:00:00+00:00", "Bilbao", 404, 3]


def test_generated_code_passes_strict_type_checking(generated: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", "--config-file=", "client.py", "server.py"],
        cwd=generated,
        capture_output=True,
        text=True,
        timeout=100,
    )
    assert result.returncode == 0, result.stdout


async def test_mcp_server_over_stdio(generated: Path) -> None:
    parameters = StdioServerParameters(
        command=sys.executable, args=["server.py"], cwd=str(generated)
    )
    async with Client(parameters, read_timeout_seconds=30) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert "get_product" in tools
        assert not any("cart" in name or "newsletter" in name for name in tools)
        assert tools["get_product"].description == "GET /api/products/{product_id}"
        annotations = tools["get_product"].annotations
        assert annotations is not None
        assert annotations.read_only_hint

        good = await client.call_tool("get_product", {"product_id": 12})
        assert not good.is_error
        assert json.loads(good.content[0].model_dump()["text"])["warranty_months"] == 24
        missing = await client.call_tool("get_product", {"product_id": 9999})
        assert missing.is_error
        assert "answered 404" in missing.content[0].model_dump()["text"]
        invalid = await client.call_tool("get_product", {"product_id": "x"})
        assert invalid.is_error
