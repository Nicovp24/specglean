"""Turn inferred schemas into named models shared by every generator."""

from collections.abc import Iterator
from dataclasses import dataclass, field

from specglean.infer.model import Api, Endpoint, Schema
from specglean.infer.names import pascal, singular_phrase, snake, unique
from specglean.infer.schema import merge_schemas

_WRAPPERS = frozenset(
    {
        "content",
        "data",
        "entries",
        "hits",
        "items",
        "list",
        "nodes",
        "objects",
        "records",
        "results",
        "rows",
        "values",
    }
)
_RESERVED = frozenset(
    {
        "Any",
        "ApiError",
        "AsyncClient",
        "BaseModel",
        "Client",
        "ConfigDict",
        "Field",
        "Literal",
        "None",
        "TypeAdapter",
        "True",
        "False",
        "UUID",
    }
)
MIN_SHARED_FIELDS = 3
"""Smaller objects, such as ``{id, name}``, are too common to be the same model everywhere."""

Key = tuple[object, ...]


@dataclass(frozen=True, slots=True)
class Context:
    """Where an object was found."""

    noun: str
    """What the endpoint is about, such as ``Product``."""
    place: str = ""
    """Field that holds the object; empty for the body itself and for generic wrappers."""

    def child(self, name: str) -> "Context":
        return Context(self.noun, "" if name.lower() in _WRAPPERS else name)


@dataclass(frozen=True, slots=True)
class Model:
    name: str
    schema: Schema
    context: Context


@dataclass(slots=True)
class _Cluster:
    schema: Schema
    context: Context
    names: list[str]


@dataclass(slots=True)
class Registry:
    """Maps every object schema of an API to a named model."""

    _by_key: dict[Key, Model] = field(default_factory=dict)

    @property
    def models(self) -> list[Model]:
        return list(self._by_key.values())

    def find(self, schema: Schema, context: Context) -> Model:
        return self._by_key[_key(schema, context)]


def is_model(schema: Schema) -> bool:
    return "object" in schema.types and bool(schema.properties)


def _key(schema: Schema, context: Context) -> Key:
    """Structural identity: same field names, recursively. Scalar types may differ."""
    if is_model(schema):
        fields = sorted(
            (item.name, _key(item.schema_, context.child(item.name))) for item in schema.properties
        )
        shared = len(fields) >= MIN_SHARED_FIELDS
        return ("object", "" if shared else context.place or context.noun, *fields)
    if schema.items:
        return _key(schema.items, context)
    if schema.additional:
        return ("map", _key(schema.additional, context))
    return ()


def noun_of(endpoint: Endpoint) -> str:
    words = [part for part in endpoint.path if isinstance(part, str) and snake(part)]
    return pascal(singular_phrase(words[-1])) if words else "Root"


def roots(endpoint: Endpoint) -> Iterator[tuple[Schema, Context]]:
    """Every body of an endpoint."""
    if endpoint.request_body:
        yield endpoint.request_body, request_context(endpoint)
    for response in endpoint.responses:
        if response.body:
            yield response.body, response_context(endpoint, response.status)


def request_context(endpoint: Endpoint) -> Context:
    return Context(f"{pascal(endpoint.name)}Request")


def response_context(endpoint: Endpoint, status: int) -> Context:
    return Context(noun_of(endpoint) if 200 <= status < 300 else "ErrorBody")


def _walk(schema: Schema, context: Context, name: str) -> Iterator[tuple[Schema, Context, str]]:
    """Visit every object with the name it would like to have."""
    if is_model(schema):
        yield schema, context, name
    for item in schema.properties:
        child = context.child(item.name)
        many = "array" in item.schema_.types
        own = singular_phrase(item.name) if many else item.name
        yield from _walk(item.schema_, child, pascal(own) if child.place else context.noun)
    if schema.items:
        yield from _walk(schema.items, context, name)
    if schema.additional:
        yield from _walk(schema.additional, context, f"{name}Value")


def _is_page(schema: Schema) -> bool:
    return is_model(schema) and any(
        item.name.lower() in _WRAPPERS and "array" in item.schema_.types
        for item in schema.properties
    )


def build_registry(api: Api) -> Registry:
    clusters: dict[Key, _Cluster] = {}
    for endpoint in api.endpoints:
        for root, root_context in roots(endpoint):
            suffix = "Page" if _is_page(root) else ""
            for schema, context, name in _walk(root, root_context, root_context.noun + suffix):
                key = _key(schema, context)
                if cluster := clusters.get(key):
                    cluster.schema = merge_schemas(cluster.schema, schema)
                else:
                    second = f"{name}Detail" if schema is root else f"{root_context.noun}{name}"
                    clusters[key] = _Cluster(schema, context, [name, second])
    registry = Registry()
    taken: set[str] = set(_RESERVED)
    for key, cluster in clusters.items():
        usable = [name for name in cluster.names if name.isidentifier() and name not in taken]
        fallback = cluster.names[0] if cluster.names[0].isidentifier() else "Value"
        name = usable[0] if usable else unique(f"{fallback}Model", taken)
        taken.add(name)
        registry._by_key[key] = Model(name, cluster.schema, cluster.context)
    return registry
