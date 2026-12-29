"""The inferred API. Every generator reads this model, so their outputs cannot disagree."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

JsonType = Literal["string", "integer", "number", "boolean", "array", "object"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Property(_Frozen):
    name: str
    schema_: "Schema"
    required: bool


class Schema(_Frozen):
    """What was observed at one position. Several types mean a union; none means unknown."""

    types: tuple[JsonType, ...] = ()
    nullable: bool = False
    format: str | None = None
    properties: tuple[Property, ...] = ()
    additional: "Schema | None" = None
    """Set for maps whose keys are data."""
    items: "Schema | None" = None
    samples: int = 0


class Parameter(_Frozen):
    name: str
    schema_: Schema
    required: bool
    always_sent: bool = False
    """A query parameter present in every sample. That is a habit of the site, not a rule."""


class ResponseModel(_Frozen):
    status: int
    media_type: str | None
    body: Schema | None


class Endpoint(_Frozen):
    name: str
    """Unique snake_case operation name."""
    description: str = ""
    method: str
    origin: str
    path: tuple[str | Parameter, ...]
    query: tuple[Parameter, ...] = ()
    headers: tuple[str, ...] = ()
    request_body: Schema | None = None
    responses: tuple[ResponseModel, ...] = ()
    executed: bool
    samples: int

    @property
    def template(self) -> str:
        parts = [part if isinstance(part, str) else f"{{{part.name}}}" for part in self.path]
        return "/" + "/".join(parts)

    @property
    def success(self) -> Schema | None:
        """Body of the first successful JSON response."""
        for response in self.responses:
            if 200 <= response.status < 300 and response.body is not None:
                return response.body
        return None


class Api(_Frozen):
    title: str
    endpoints: tuple[Endpoint, ...]

    @property
    def origins(self) -> tuple[str, ...]:
        """Origins by number of executed endpoints, the main one first."""
        counts: dict[str, int] = {}
        for endpoint in self.endpoints:
            counts[endpoint.origin] = counts.get(endpoint.origin, 0) + endpoint.executed
        return tuple(sorted(counts, key=lambda origin: -counts[origin]))
