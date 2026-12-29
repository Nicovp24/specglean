"""What is kept from a captured exchange. Nothing here holds a raw value by default."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

ScalarType = Literal["string", "integer", "number", "boolean", "null"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Scalar(_Frozen):
    kind: Literal["scalar"] = "scalar"
    type: ScalarType
    format: str | None = None
    """What a string looks like: ``uuid``, ``date-time``, ``integer``..."""
    digest: str | None = None
    """Keyed hash: equal values share it within a session, and it cannot be reversed."""
    sample: str | int | float | bool | None = None
    """The real value, only with ``--keep-values`` and never for sensitive data."""


class Array(_Frozen):
    kind: Literal["array"] = "array"
    items: list["Shape"]
    length: int
    """Original length; ``items`` may be shorter."""


class Object(_Frozen):
    kind: Literal["object"] = "object"
    fields: dict[str, "Shape"]


Shape = Annotated[Scalar | Array | Object, Field(discriminator="kind")]


class QueryParameter(_Frozen):
    name: str
    value: Scalar


class Segment(_Frozen):
    literal: str | None
    """The text itself, or ``None`` when it looks like data."""
    value: Scalar
    """Always present: its digest tells whether the segment also appears in a response."""


class Location(_Frozen):
    origin: str
    path: list[Segment]
    query: list[QueryParameter] = []

    def __str__(self) -> str:
        segments = [
            segment.literal
            if segment.literal is not None
            else f"{{{segment.value.format or segment.value.type}}}"
            for segment in self.path
        ]
        return f"{self.origin}/{'/'.join(segments)}"


class Exchange(_Frozen):
    method: str
    location: Location
    page: Location | None
    """The document that made the request."""
    executed: bool
    """False when the policy blocked it: the request was seen, the response never existed."""
    status: int | None = None
    media_type: str | None = None
    request_headers: list[str] = []
    """Names of non-standard request headers, without their values."""
    request_body: Shape | None = None
    response_body: Shape | None = None
    body_note: str | None = None
    """Why a body is missing, when that is not obvious."""


Array.model_rebuild()
Object.model_rebuild()
