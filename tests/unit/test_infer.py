import random
from typing import Any

import pytest
from openapi_spec_validator import validate

from specglean.capture.model import Exchange
from specglean.capture.redact import Redactor
from specglean.generate import to_openapi
from specglean.infer import Api, infer_api
from specglean.infer.names import operation_name, singular

REDACTOR = Redactor()


def seen(path: str, body: object = None, method: str = "GET", status: int = 200) -> Exchange:
    executed = method == "GET"
    return Exchange(
        method=method,
        location=REDACTOR.location(f"https://shop.test{path}"),
        page=None,
        executed=executed,
        status=status if executed else None,
        media_type="application/json",
        response_body=REDACTOR.shape(body) if executed else None,
        request_body=None if executed else REDACTOR.shape(body),
    )


def templates(api: Api) -> list[str]:
    return [f"{endpoint.method} {endpoint.template}" for endpoint in api.endpoints]


def response(api: Api, index: int = 0) -> dict[str, Any]:
    document = to_openapi(api)
    validate(document)  # type: ignore[arg-type, unused-ignore]
    operation = next(iter(list(document["paths"].values())[index].values()))
    schema: dict[str, Any] = operation["responses"]["200"]["content"]["application/json"]["schema"]
    if "$ref" in schema:
        name = schema["$ref"].rpartition("/")[2]
        return dict(document["components"]["schemas"][name])
    return schema


def test_identifiers_become_parameters_and_literals_stay() -> None:
    api = infer_api(
        [
            seen("/api/products/1", {"id": 1}),
            seen("/api/products/2", {"id": 2}),
            seen("/api/products/featured", [{"id": 1}]),
        ]
    )
    assert templates(api) == ["GET /api/products/{product_id}", "GET /api/products/featured"]


def test_one_slug_is_a_parameter_when_the_parent_lists_it() -> None:
    listing = seen("/api/categories", [{"slug": "desks"}, {"slug": "lamps"}])
    detail = seen("/api/categories/desks", {"slug": "desks"})
    assert templates(infer_api([listing, detail])) == [
        "GET /api/categories",
        "GET /api/categories/{category}",
    ]
    assert templates(infer_api([detail])) == ["GET /api/categories/desks"]


def test_listed_values_only_affect_their_own_children() -> None:
    api = infer_api([seen("/api/kinds", ["orders", "x"]), seen("/api/orders", [{"id": 1}])])
    assert templates(api) == ["GET /api/kinds", "GET /api/orders"]


def test_three_siblings_with_one_shape_are_a_parameter() -> None:
    tags = [seen(f"/tags/{name}/posts", {"title": "t", "body": "b"}) for name in ("a", "b", "c")]
    assert templates(infer_api(tags[:2])) == ["GET /tags/a/posts", "GET /tags/b/posts"]
    assert templates(infer_api(tags)) == ["GET /tags/{tag}/posts"]


def test_siblings_with_different_shapes_stay_apart() -> None:
    api = infer_api([seen("/api/a", {"x": 1}), seen("/api/b", {"y": 1}), seen("/api/c", {"z": 1})])
    assert len(api.endpoints) == 3


def test_missing_routes_and_non_json_are_ignored() -> None:
    html = seen("/fragment").model_copy(update={"response_body": None, "media_type": "text/html"})
    assert infer_api([seen("/gone", {"detail": "x"}, status=404), html]).endpoints == ()


def test_field_types() -> None:
    api = infer_api(
        [
            seen("/a", {"price": 1, "when": "2026-01-02", "gone": None, "only_once": 1}),
            seen("/a", {"price": 1.5, "when": "2026-01-03", "gone": "x"}),
        ]
    )
    schema = response(api)
    assert schema["properties"] == {
        "price": {"type": "number"},
        "when": {"type": "string", "format": "date"},
        "gone": {"type": ["string", "null"]},
        "only_once": {"type": "integer"},
    }
    assert schema["required"] == ["price", "when", "gone"]


def test_one_sample_proves_nothing_is_required() -> None:
    assert "required" not in response(infer_api([seen("/a", {"x": 1})]))


def test_mixed_types_are_a_union_and_empty_lists_are_unknown() -> None:
    api = infer_api([seen("/a", {"v": 1, "l": []}), seen("/a", {"v": "x", "l": []})])
    assert response(api)["properties"] == {
        "v": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        "l": {"type": "array", "items": {}},
    }


def test_objects_keyed_by_data_are_maps() -> None:
    api = infer_api([seen("/a", {"17": {"n": 1}, "18": {"n": 2}})])
    schema = response(api)
    assert schema["type"] == "object"
    assert set(schema["additionalProperties"]) == {"$ref"}


def test_pages_of_different_things_do_not_share_a_model() -> None:
    api = infer_api(
        [
            seen("/orders", {"items": [{"id": 1, "total": 2, "paid": True}], "page": 1, "size": 1}),
            seen("/users", {"items": [{"id": 1, "nick": "a", "age": 2}], "page": 1, "size": 1}),
        ]
    )
    names = set(to_openapi(api)["components"]["schemas"])
    assert names == {"OrderPage", "Order", "UserPage", "User"}


def test_the_same_object_in_two_endpoints_shares_a_model() -> None:
    api = infer_api(
        [
            seen("/orders", [{"id": 1, "total": 2, "note": None}]),
            seen("/recent", [{"id": 1, "total": 2.5, "note": "x"}]),
        ]
    )
    schemas = to_openapi(api)["components"]["schemas"]
    assert list(schemas) == ["Order"]
    assert schemas["Order"]["properties"]["total"] == {"type": "number"}
    assert schemas["Order"]["properties"]["note"] == {"type": ["string", "null"]}


def test_query_parameters() -> None:
    api = infer_api([seen("/a?page=1&tag=x&tag=y", [1]), seen("/a?page=2", [1])])
    by_name = {parameter.name: parameter for parameter in api.endpoints[0].query}
    assert by_name["page"].always_sent
    assert not by_name["page"].required
    assert by_name["page"].schema_.types == ("integer",)
    assert not by_name["tag"].always_sent
    assert by_name["tag"].schema_.types == ("array",)


def test_blocked_writes_are_documented_without_responses() -> None:
    api = infer_api([seen("/api/cart/items", {"product_id": 1}, method="POST")])
    document = to_openapi(api)
    validate(document)  # type: ignore[arg-type, unused-ignore]
    operation = document["paths"]["/api/cart/items"]["post"]
    assert operation["operationId"] == "create_cart_item"
    assert operation["x-specglean"]["executed"] is False
    assert list(operation["responses"]) == ["default"]


def test_order_of_exchanges_does_not_matter() -> None:
    exchanges = [
        seen("/api/categories", [{"slug": "desks", "n": 1}]),
        seen("/api/categories/desks", {"slug": "desks", "n": None}),
        *(seen(f"/api/products/{n}", {"id": n, "x": n / 2, "y": None}) for n in range(1, 6)),
    ]
    expected = to_openapi(infer_api(exchanges))
    for seed in range(5):
        shuffled = random.Random(seed).sample(exchanges, len(exchanges))  # noqa: S311
        assert to_openapi(infer_api(shuffled)) == expected


@pytest.mark.parametrize(
    ("method", "key", "is_list", "expected"),
    [
        ("GET", ("api", "v2", "products"), True, "list_products"),
        ("GET", ("api", "products", None), False, "get_product"),
        ("GET", ("api", "products", None, "reviews"), True, "list_product_reviews"),
        ("DELETE", ("cart", "items", None), False, "delete_cart_item"),
        ("GET", ("api",), False, "get_api"),
        ("GET", ("",), False, "get"),
    ],
)
def test_operation_names(
    method: str, key: tuple[str | None, ...], is_list: bool, expected: str
) -> None:
    assert operation_name(method, key, is_list) == expected


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("categories", "category"),
        ("boxes", "box"),
        ("shelves", "shelf"),
        ("status", "status"),
        ("stores", "store"),
        ("address", "address"),
        ("movies", "movie"),
    ],
)
def test_singular(word: str, expected: str) -> None:
    assert singular(word) == expected
