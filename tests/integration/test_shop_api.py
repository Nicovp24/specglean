from pathlib import Path

import httpx2
import pytest

from examples.shop.__main__ import SPEC_PATH, render_spec
from examples.shop.app import create_app


@pytest.fixture
async def client() -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=create_app())
    return httpx2.AsyncClient(transport=transport, base_url="http://shop.test")


def test_reference_spec_is_up_to_date() -> None:
    assert Path(SPEC_PATH).read_text(encoding="utf-8") == render_spec(), (
        "run: uv run python -m examples.shop --export"
    )


@pytest.mark.parametrize("path", ["/openapi.json", "/docs", "/redoc"])
async def test_specification_is_not_served(client: httpx2.AsyncClient, path: str) -> None:
    response = await client.get(path)
    assert response.headers["content-type"].startswith("text/html")
    assert "/api/products" not in response.text


async def test_pagination(client: httpx2.AsyncClient) -> None:
    first = (await client.get("/api/products", params={"page": 1})).json()
    second = (await client.get("/api/products", params={"page": 2})).json()
    assert first["total"] == 48
    assert len(first["items"]) == 12
    assert {p["id"] for p in first["items"]}.isdisjoint(p["id"] for p in second["items"])


async def test_optional_nullable_and_mixed_numbers(client: httpx2.AsyncClient) -> None:
    odd = (await client.get("/api/products/1")).json()
    even = (await client.get("/api/products/12")).json()
    assert "warranty_months" not in odd
    assert odd["discount_percent"] is None
    assert isinstance(odd["price"], float)
    assert even["warranty_months"] == 24
    assert isinstance(even["price"], int)


async def test_review_cursor(client: httpx2.AsyncClient) -> None:
    first = (await client.get("/api/products/7/reviews")).json()
    second = (await client.get("/api/products/7/reviews", params={"cursor": "r3"})).json()
    assert first["next_cursor"] == "r3"
    assert first["items"][0]["id"] != second["items"][0]["id"]
