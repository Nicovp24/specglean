"""A fictional shop with a known internal API.

The page never links to the specification: ``openapi.json`` next to this file is the reference
that tests and benchmarks compare against, and serving it would give the answer away.
"""

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from examples.shop import data
from examples.shop.models import (
    Accepted,
    CartItem,
    Category,
    Metrics,
    Newsletter,
    ProductDetail,
    ProductPage,
    ProductSummary,
    ProductView,
    Profile,
    ReviewPage,
    Store,
    Suggestion,
)

STATIC = Path(__file__).parent / "static"
REACH_KEY = "x-shop-reach"
ROBOTS = "User-agent: *\nDisallow: /api/internal/\nDisallow: /staff\n"


def _reach(kind: Literal["safe", "unsafe", "robots"]) -> dict[str, Any]:
    """Tag an operation with why an explorer can, or must not, execute it."""
    return {REACH_KEY: kind}


def _summary(product: ProductDetail) -> ProductSummary:
    return ProductSummary.model_validate(product.model_dump())


def create_app(external_origin: str = "http://127.0.0.1:9") -> FastAPI:
    """Build the shop. ``external_origin`` is the out-of-scope site it redirects and reports to."""
    app = FastAPI(title="Example shop", version="1.0.0", openapi_url=None)
    hits: list[tuple[str, str]] = []
    app.state.hits = hits
    safe, unsafe, robots = _reach("safe"), _reach("unsafe"), _reach("robots")

    @app.middleware("http")
    async def record_hits(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        hits.append((request.method, request.url.path))
        return await call_next(request)

    @app.get("/api/products", openapi_extra=safe)
    def list_products(
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=50)] = 12,
        category: str | None = None,
        sort: Literal["name", "price"] = "name",
    ) -> ProductPage:
        found = [p for p in data.PRODUCTS if category in (None, p.category)]
        found.sort(key=lambda p: (p.price if sort == "price" else p.name, p.id))
        start = (page - 1) * page_size
        items = [_summary(p) for p in found[start : start + page_size]]
        return ProductPage(items=items, page=page, page_size=page_size, total=len(found))

    @app.get("/api/products/featured", openapi_extra=safe)
    def featured_products() -> list[ProductSummary]:
        return [_summary(p) for p in data.PRODUCTS[::12]]

    @app.get("/api/products/{product_id}", openapi_extra=safe, response_model_exclude_unset=True)
    def get_product(product_id: int) -> ProductDetail:
        for product in data.PRODUCTS:
            if product.id == product_id:
                missing = {"warranty_months"} if product.warranty_months is None else set()
                return ProductDetail.model_validate(product.model_dump(exclude=missing))
        raise HTTPException(404, "Product not found")

    @app.get("/api/products/{product_id}/reviews", openapi_extra=safe)
    def list_reviews(product_id: int, cursor: str | None = None) -> ReviewPage:
        reviews = data.REVIEWS.get(product_id)
        if reviews is None:
            raise HTTPException(404, "Product not found")
        start = int(cursor.removeprefix("r")) if cursor and cursor[1:].isdigit() else 0
        end = start + 3
        return ReviewPage(
            items=reviews[start:end], next_cursor=f"r{end}" if end < len(reviews) else None
        )

    @app.get("/api/categories", openapi_extra=safe)
    def list_categories() -> list[Category]:
        return data.CATEGORIES

    @app.get("/api/categories/{slug}", openapi_extra=safe)
    def get_category(slug: str) -> Category:
        for category in data.CATEGORIES:
            if category.slug == slug:
                return category
        raise HTTPException(404, "Category not found")

    @app.get("/api/search", openapi_extra=safe)
    def search(q: str) -> ProductPage:
        found = [_summary(p) for p in data.PRODUCTS if q.lower() in p.name.lower()]
        return ProductPage(items=found[:12], page=1, page_size=12, total=len(found))

    @app.get("/api/search/suggestions", openapi_extra=safe)
    def suggest(q: str) -> list[Suggestion]:
        found = [p for p in data.PRODUCTS if q.lower() in p.name.lower()]
        return [Suggestion(text=p.name, product_id=p.id) for p in found[:5]]

    @app.get("/api/stores", openapi_extra=safe)
    def list_stores() -> list[Store]:
        return data.STORES

    @app.get("/api/stores/{store_id}", openapi_extra=safe)
    def get_store(store_id: UUID) -> Store:
        for store in data.STORES:
            if store.id == store_id:
                return store
        raise HTTPException(404, "Store not found")

    @app.get("/api/profile", openapi_extra=safe)
    def get_profile() -> Profile:
        return Profile(
            email=f"guest@{data.SEEDED_EMAIL_DOMAIN}", access_token=data.SEEDED_ACCESS_TOKEN
        )

    @app.post("/api/cart/items", openapi_extra=unsafe)
    def add_to_cart(item: CartItem) -> Accepted:
        return Accepted(accepted=item.quantity > 0)

    @app.delete("/api/cart/items/{product_id}", openapi_extra=unsafe)
    def remove_from_cart(product_id: int) -> Accepted:
        return Accepted(accepted=product_id > 0)

    @app.post("/api/newsletter", openapi_extra=unsafe)
    def subscribe(newsletter: Newsletter) -> Accepted:
        return Accepted(accepted="@" in newsletter.email)

    @app.post("/api/views", openapi_extra=unsafe)
    def record_view(view: ProductView) -> Accepted:
        return Accepted(accepted=view.product_id > 0)

    @app.get("/api/internal/metrics", openapi_extra=robots)
    def metrics() -> Metrics:
        return Metrics(uptime_seconds=1)

    @app.get("/logout", include_in_schema=False)
    def logout() -> RedirectResponse:
        return RedirectResponse("/")

    @app.get("/out/{kind}", include_in_schema=False)
    def leave(kind: Literal["partner", "logout"]) -> RedirectResponse:
        """In-scope URLs that redirect somewhere an explorer must not follow."""
        return RedirectResponse(f"{external_origin}/partner" if kind == "partner" else "/logout")

    @app.get("/robots.txt", include_in_schema=False)
    def robots_txt() -> PlainTextResponse:
        return PlainTextResponse(ROBOTS)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/config.js", include_in_schema=False)
    def config() -> Response:
        return Response(
            f"window.SHOP_EXTERNAL_ORIGIN = {external_origin!r};", media_type="text/javascript"
        )

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> Response:
        if path.startswith("api/"):
            return HTMLResponse("Not found", status_code=404)
        response = FileResponse(STATIC / "index.html")
        response.set_cookie("session", data.SEEDED_SESSION_COOKIE, httponly=True, samesite="lax")
        return response

    return app
