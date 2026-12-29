"""Response and request models. Together they are the ground truth for schema inference."""

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field, PlainSerializer, WithJsonSchema


def _compact_number(value: float) -> int | float:
    return int(value) if value.is_integer() else value


Money = Annotated[
    float,
    PlainSerializer(_compact_number),
    WithJsonSchema({"type": "number"}, mode="serialization"),
]
"""A number that reaches the wire as 25 or 25.5, as many real APIs do."""

Omitted = Annotated[int | None, WithJsonSchema({"type": "integer"})]
"""Left out of the response instead of being null."""

Email = Annotated[str, WithJsonSchema({"type": "string", "format": "email"})]


class Category(BaseModel):
    slug: str
    name: str
    product_count: int


class ProductSummary(BaseModel):
    id: int
    name: str
    category: str
    price: Money
    in_stock: bool
    discount_percent: int | None = Field(description="Always present, null without a discount.")


class Dimensions(BaseModel):
    width_cm: float
    height_cm: float
    depth_cm: float


class ProductDetail(ProductSummary):
    description: str
    tags: list[str]
    created_at: datetime
    dimensions: Dimensions
    warranty_months: Omitted = Field(
        default=None, description="Omitted from the response when there is no warranty."
    )


class ProductPage(BaseModel):
    items: list[ProductSummary]
    page: int
    page_size: int
    total: int


class Review(BaseModel):
    id: int
    rating: int
    comment: str
    author_email: Email
    verified: bool


class ReviewPage(BaseModel):
    items: list[Review]
    next_cursor: str | None


class Suggestion(BaseModel):
    text: str
    product_id: int


class Store(BaseModel):
    id: uuid.UUID
    city: str
    phone: str
    opened_on: date


class Profile(BaseModel):
    email: Email
    access_token: str


class CartItem(BaseModel):
    product_id: int
    quantity: int = 1


class Newsletter(BaseModel):
    email: str


class ProductView(BaseModel):
    product_id: int


class Accepted(BaseModel):
    accepted: bool


class Metrics(BaseModel):
    uptime_seconds: int
