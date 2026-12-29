import json

import pytest

from specglean.capture.model import Array, Object, Scalar
from specglean.capture.redact import Redactor, classify, custom_header_names, media_type_of


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("42", "integer"),
        ("0", "integer"),
        ("007", "digits"),
        ("-4.5", "number"),
        ("true", "boolean"),
        ("4b3c9f0e-1a2b-4c3d-8e9f-0a1b2c3d4e5f", "uuid"),
        ("ana@shopper.example", "email"),
        ("https://a.test/x?y=1", "uri"),
        ("2026-01-02", "date"),
        ("2026-13-45", None),
        ("2026-01-02T03:04:05Z", "date-time"),
        ("+34 600 000 001", "phone"),
        ("eyJhbGciOi.eyJzdWIi.c2ln", "jwt"),
        ("tok_live_9aF3kLm2Qx7Zr5Tb8Vn1", "token"),
        ("Oak Compact Desk", None),
        ("internationalisation-guidelines", None),
        ("", None),
    ],
)
def test_classify(text: str, expected: str | None) -> None:
    assert classify(text) == expected


SECRETS = {
    "name": "Ana Example",
    "email": "ana@shopper.example",
    "note": "call +34 600 000 001",
    "ids": [123456, 123457],
    "price": 19.95,
    "address": {"street": "Fake Street 12"},
    "by_user": {"ana@shopper.example": 1, "Ana Example": 2},
}
LEAKS = ["Ana", "shopper", "600", "123456", "19.95", "Fake Street"]


def test_no_value_survives_by_default() -> None:
    stored = Redactor().shape(SECRETS).model_dump_json()
    assert [leak for leak in LEAKS if leak in stored] == []


def test_types_and_formats_survive() -> None:
    shape = Redactor().shape({"id": 1, "price": 1.5, "ok": True, "none": None, "tags": ["a", "b"]})
    assert isinstance(shape, Object)
    kinds = {k: v.type if isinstance(v, Scalar) else v.kind for k, v in shape.fields.items()}
    assert kinds == {
        "id": "integer",
        "price": "number",
        "ok": "boolean",
        "none": "null",
        "tags": "array",
    }


def test_equality_survives_within_a_session_only() -> None:
    first, second = Redactor(), Redactor()
    assert first.scalar(7).digest == first.scalar("7").digest
    assert first.scalar(7).digest != first.scalar(8).digest
    assert first.scalar(7).digest != second.scalar(7).digest


def test_keep_values_still_hides_sensitive_data() -> None:
    stored = Redactor(keep_values=True).shape(SECRETS).model_dump_json()
    assert "19.95" in stored
    assert "Fake Street" not in stored
    assert '"ana@' not in stored


def test_location_drops_credentials_fragment_and_values() -> None:
    location = Redactor().location(
        "https://ana:pw@Shop.test:8443/users/42/orders?token=abc&page=3#secret"
    )
    assert str(location) == "https://shop.test:8443/users/{integer}/orders"
    assert [parameter.name for parameter in location.query] == ["token", "page"]
    assert not any(leak in location.model_dump_json() for leak in ("ana", "pw", "abc", "secret"))


def test_path_segments_that_look_like_data_are_hidden() -> None:
    location = Redactor().location("https://shop.test/u/ana%40shopper.example/Ana%20Example")
    assert str(location) == "https://shop.test/u/{email}/{string}"


def test_bodies() -> None:
    redactor = Redactor()
    form = redactor.body(b"email=a%40b.test&n=1", "application/x-www-form-urlencoded")
    assert isinstance(form, Object)
    assert list(form.fields) == ["email", "n"]
    assert redactor.body(b"{broken", "application/json") is None
    assert redactor.body(b"[" * 100_000, "application/json") is None
    assert redactor.body(b"<p>", "text/html") is None
    assert redactor.body(b"[1]", "application/problem+json") is not None


def test_long_arrays_and_deep_values_are_bounded() -> None:
    redactor = Redactor()
    array = redactor.shape(list(range(200)))
    assert isinstance(array, Array)
    assert (len(array.items), array.length) == (50, 200)
    deep: object = 1
    for _ in range(200):
        deep = [deep]
    assert "truncated" in json.dumps(redactor.shape(deep).model_dump())


def test_headers_keep_names_only() -> None:
    headers = {"X-Api-Key": "k", "Cookie": "c", "Accept": "*/*", "Authorization": "Bearer x"}
    assert custom_header_names(headers) == ["authorization", "x-api-key"]
    assert media_type_of("Application/JSON; charset=utf-8") == "application/json"
    assert media_type_of("nonsense") is None


@pytest.mark.parametrize(
    ("url", "route"),
    [
        ("https://a.test/product/7?x=1#reviews", "/product/{integer}"),
        ("https://a.test/#/stops/7?day=2026-01-01", "/#/stops/{integer}"),
        ("https://a.test/app#!/users/ana%40shopper.example", "/app#/users/{email}"),
    ],
)
def test_routes_include_hash_routing(url: str, route: str) -> None:
    assert Redactor().route(url) == route
