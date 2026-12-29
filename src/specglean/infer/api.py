"""Build the API model from captured exchanges."""

from collections import defaultdict
from collections.abc import Sequence
from urllib.parse import urlsplit

from specglean.capture.model import Exchange, QueryParameter, Scalar
from specglean.infer.model import Api, Endpoint, Parameter, ResponseModel, Schema
from specglean.infer.names import operation_name, parameter_name, unique
from specglean.infer.routes import PathKey, group_routes, split_origins
from specglean.infer.schema import MIN_SAMPLES_FOR_REQUIRED, infer_parameter, infer_schema

_MISSING = frozenset({404, 405, 410})
"""A route that only ever answered this way is not an endpoint."""


def infer_api(exchanges: Sequence[Exchange]) -> Api:
    """Pure function: the same exchanges always produce the same model."""
    endpoints: list[Endpoint] = []
    taken: set[str] = set()
    for origin, from_origin in split_origins(exchanges).items():
        grouped: dict[tuple[PathKey, str], list[Exchange]] = defaultdict(list)
        # Blocked requests have no responses, so grouping them along with the rest
        # lets them reuse what the executed ones proved about the path.
        for key, members in group_routes(from_origin).items():
            for exchange in members:
                if _is_api_call(exchange):
                    grouped[key, exchange.method].append(exchange)
        for (key, method), members in sorted(grouped.items(), key=_sort_key):
            if all(exchange.status in _MISSING for exchange in members):
                continue
            endpoint = _build(origin, key, method, members, taken)
            taken.add(endpoint.name)
            endpoints.append(endpoint)
    hosts = {urlsplit(endpoint.origin).netloc for endpoint in endpoints}
    return Api(title=" + ".join(sorted(hosts)) or "Empty API", endpoints=tuple(endpoints))


def _sort_key(item: tuple[tuple[PathKey, str], list[Exchange]]) -> tuple[list[str], str]:
    (key, method), _ = item
    return ["" if part is None else part for part in key], method


def _is_api_call(exchange: Exchange) -> bool:
    """Scripts also fetch HTML fragments, images or files. Those are not part of a JSON API."""
    if not exchange.executed:
        return True
    return exchange.response_body is not None or exchange.status == 204


def _build(
    origin: str, key: PathKey, method: str, members: list[Exchange], taken: set[str]
) -> Endpoint:
    executed = [exchange for exchange in members if exchange.executed]
    responses = _responses(executed)
    path = _path(key, members)
    draft = Endpoint(
        name="draft",
        method=method,
        origin=origin,
        path=path,
        query=_query(members),
        headers=tuple(sorted({name for exchange in members for name in exchange.request_headers})),
        request_body=_request_body(members),
        responses=responses,
        executed=bool(executed),
        samples=len(members),
    )
    name = operation_name(method, key, _returns_list(draft.success))
    return draft.model_copy(update={"name": unique(name, taken)})


def _path(key: PathKey, members: list[Exchange]) -> tuple[str | Parameter, ...]:
    path: list[str | Parameter] = []
    names: list[str] = []
    for position, literal in enumerate(key):
        if literal is not None:
            path.append(literal)
            continue
        schema = infer_parameter([exchange.location.path[position].value for exchange in members])
        previous = next((part for part in reversed(key[:position]) if part), None)
        is_identifier = schema.types != ("string",) or schema.format is not None
        names.append(parameter_name(previous, is_identifier, names))
        path.append(Parameter(name=names[-1], schema_=schema, required=True))
    return tuple(path)


def _query(members: list[Exchange]) -> tuple[Parameter, ...]:
    values: dict[str, list[Scalar]] = defaultdict(list)
    present: dict[str, int] = defaultdict(int)
    repeated: set[str] = set()
    for exchange in members:
        by_name: dict[str, list[QueryParameter]] = defaultdict(list)
        for parameter in exchange.location.query:
            if not parameter.name.startswith("<"):
                by_name[parameter.name].append(parameter)
        for name, found in by_name.items():
            present[name] += 1
            values[name] += [parameter.value for parameter in found]
            if len(found) > 1:
                repeated.add(name)
    parameters = []
    for name in sorted(values):
        schema = infer_parameter(values[name])
        if name in repeated:
            schema = Schema(types=("array",), items=schema, samples=present[name])
        always = len(members) >= MIN_SAMPLES_FOR_REQUIRED and present[name] == len(members)
        parameters.append(Parameter(name=name, schema_=schema, required=False, always_sent=always))
    return tuple(parameters)


def _request_body(members: list[Exchange]) -> Schema | None:
    bodies = [exchange.request_body for exchange in members if exchange.request_body is not None]
    return infer_schema(bodies) if bodies else None


def _responses(executed: list[Exchange]) -> tuple[ResponseModel, ...]:
    by_status: dict[int, list[Exchange]] = defaultdict(list)
    for exchange in executed:
        if exchange.status is not None:
            by_status[exchange.status].append(exchange)
    responses = []
    for status, members in sorted(by_status.items()):
        bodies = [member.response_body for member in members if member.response_body is not None]
        media_type = next((member.media_type for member in members if member.media_type), None)
        body = infer_schema(bodies) if bodies else None
        responses.append(ResponseModel(status=status, media_type=media_type, body=body))
    return tuple(responses)


def _returns_list(schema: Schema | None) -> bool:
    """True for arrays and for objects that wrap one array of objects, as paginated lists do."""
    if schema is None:
        return False
    if schema.types == ("array",):
        return True
    lists = [
        item.schema_
        for item in schema.properties
        if item.schema_.items is not None and "object" in item.schema_.items.types
    ]
    return len(lists) == 1 and len(schema.properties) <= 8
